package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.investment_bank.client.BrokerOrderInquiryResult;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.reconciliation.OrderReconciliationApplyResult;
import com.ssafy._dollars.domain.order.reconciliation.BrokerOrderSnapshot;
import com.ssafy._dollars.domain.order.reconciliation.ReconciliationContext;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.math.BigDecimal;
import java.time.ZoneOffset;
import java.util.UUID;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.junit.jupiter.params.provider.Arguments.arguments;

class OrderReconciliationProcessorTest {

    private static final Instant NOW = Instant.parse("2026-09-23T00:00:00Z");

    @Test
    void inquiryRunsWithoutAnActiveTransactionAndTransportFailureIsRetryable() {
        Fixture fixture = fixture();
        when(fixture.contexts.prepare(fixture.claim))
                .thenReturn(new ReconciliationContextPreparation.Prepared(context()));
        when(fixture.read.inquire(context())).thenAnswer(invocation -> {
            assertThat(TransactionSynchronizationManager.isActualTransactionActive()).isFalse();
            return new BrokerOrderInquiryResult.TransportFailure("ResourceAccessException", null, 0);
        });
        when(fixture.failures.retry(fixture.claim, "TRANSPORT_FAILURE", false, NOW))
                .thenReturn(new FencedReconciliationFailureResult.RetryScheduled(
                        "TRANSPORT_FAILURE", 1, NOW.plusSeconds(2), NOW.plusSeconds(2)));

        var result = fixture.processor.process(fixture.claim);

        assertThat(result).isEqualTo(new ReconciliationProcessResult.RetryScheduled(
                41L, 1, "TRANSPORT_FAILURE", NOW.plusSeconds(2), NOW.plusSeconds(2)));
        verify(fixture.failures).retry(fixture.claim, "TRANSPORT_FAILURE", false, NOW);
    }

    @Test
    void stalePreparedClaimSkipsBrokerInquiry() {
        Fixture fixture = fixture();
        when(fixture.contexts.prepare(fixture.claim))
                .thenReturn(new ReconciliationContextPreparation.StaleClaim(41L));

        assertThat(fixture.processor.process(fixture.claim))
                .isEqualTo(new ReconciliationProcessResult.StaleClaim(41L));
        verify(fixture.read, never()).inquire(org.mockito.ArgumentMatchers.any());
    }

    @Test
    void unexpectedInquiryRuntimeExceptionPropagatesInsteadOfBecomingRetry() {
        Fixture fixture = fixture();
        when(fixture.contexts.prepare(fixture.claim))
                .thenReturn(new ReconciliationContextPreparation.Prepared(context()));
        when(fixture.read.inquire(context())).thenThrow(new IllegalStateException("programming defect"));

        assertThatThrownBy(() -> fixture.processor.process(fixture.claim))
                .isInstanceOf(IllegalStateException.class)
                .hasMessage("programming defect");
        verify(fixture.failures, never()).retry(org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.anyBoolean(),
                org.mockito.ArgumentMatchers.any());
    }

    @Test
    void notFoundDefersWithoutTreatingItAsFailure() {
        Fixture fixture = fixture();
        when(fixture.contexts.prepare(fixture.claim))
                .thenReturn(new ReconciliationContextPreparation.Prepared(context()));
        when(fixture.read.inquire(context())).thenReturn(new BrokerOrderInquiryResult.NotFound(
                LocalDate.of(2026, 9, 23), 1));
        when(fixture.failures.deferNotFound(fixture.claim, NOW))
                .thenReturn(new FencedReconciliationFailureResult.NotFoundDeferred(NOW.plusSeconds(2)));

        assertThat(fixture.processor.process(fixture.claim))
                .isEqualTo(new ReconciliationProcessResult.NotFoundDeferred(41L, NOW.plusSeconds(2)));
        verify(fixture.failures, never()).retry(org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.anyBoolean(),
                org.mockito.ArgumentMatchers.any());
    }

    @Test
    void rateLimitAndUnauthorizedAreRetryableButLocalAccountFailuresSuspend() {
        Fixture rateLimited = fixture();
        when(rateLimited.contexts.prepare(rateLimited.claim))
                .thenReturn(new ReconciliationContextPreparation.Prepared(context()));
        when(rateLimited.read.inquire(context())).thenReturn(new BrokerOrderInquiryResult.RateLimited("EGW00201", 429, 1));
        when(rateLimited.failures.retry(rateLimited.claim, "RATE_LIMITED", true, NOW))
                .thenReturn(new FencedReconciliationFailureResult.RetryScheduled(
                        "RATE_LIMITED", 1, NOW.plusSeconds(30), NOW.plusSeconds(30)));
        assertThat(rateLimited.processor.process(rateLimited.claim))
                .isInstanceOf(ReconciliationProcessResult.RetryScheduled.class);
        verify(rateLimited.failures).retry(rateLimited.claim, "RATE_LIMITED", true, NOW);

        Fixture unauthorized = fixture();
        when(unauthorized.contexts.prepare(unauthorized.claim))
                .thenReturn(new ReconciliationContextPreparation.Prepared(context()));
        when(unauthorized.read.inquire(context())).thenReturn(new BrokerOrderInquiryResult.Unauthorized(401, 1));
        when(unauthorized.failures.retry(unauthorized.claim, "UNAUTHORIZED", false, NOW))
                .thenReturn(new FencedReconciliationFailureResult.RetryScheduled(
                        "UNAUTHORIZED", 1, NOW.plusSeconds(2), NOW.plusSeconds(2)));
        assertThat(unauthorized.processor.process(unauthorized.claim))
                .isInstanceOf(ReconciliationProcessResult.RetryScheduled.class);
        verify(unauthorized.failures).retry(unauthorized.claim, "UNAUTHORIZED", false, NOW);

        Fixture local = fixture();
        when(local.contexts.prepare(local.claim))
                .thenReturn(new ReconciliationContextPreparation.Prepared(context()));
        when(local.read.inquire(context())).thenReturn(new BrokerOrderInquiryResult.LocalFailure("ACCOUNT_NOT_AVAILABLE"));
        when(local.failures.suspend(local.claim, "ACCOUNT_NOT_AVAILABLE", NOW))
                .thenReturn(new FencedReconciliationFailureResult.Suspended("ACCOUNT_NOT_AVAILABLE"));
        assertThat(local.processor.process(local.claim))
                .isEqualTo(new ReconciliationProcessResult.Suspended(41L, "ACCOUNT_NOT_AVAILABLE"));
        verify(local.failures).suspend(local.claim, "ACCOUNT_NOT_AVAILABLE", NOW);
    }

    @Test
    void tokenRefreshFailuresHaveExplicitRetryClassification() {
        Fixture unavailable = fixture();
        when(unavailable.contexts.prepare(unavailable.claim))
                .thenReturn(new ReconciliationContextPreparation.Prepared(context()));
        when(unavailable.read.inquire(context())).thenReturn(new BrokerOrderInquiryResult.LocalFailure(
                "TOKEN_REFRESH_UNAVAILABLE"));
        when(unavailable.failures.retry(unavailable.claim, "TOKEN_REFRESH_UNAVAILABLE", false, NOW))
                .thenReturn(new FencedReconciliationFailureResult.RetryScheduled(
                        "TOKEN_REFRESH_UNAVAILABLE", 1, NOW.plusSeconds(2), NOW.plusSeconds(2)));
        assertThat(unavailable.processor.process(unavailable.claim))
                .isInstanceOf(ReconciliationProcessResult.RetryScheduled.class);

        Fixture rateLimited = fixture();
        when(rateLimited.contexts.prepare(rateLimited.claim))
                .thenReturn(new ReconciliationContextPreparation.Prepared(context()));
        when(rateLimited.read.inquire(context())).thenReturn(new BrokerOrderInquiryResult.LocalFailure(
                "TOKEN_REFRESH_RATE_LIMITED"));
        when(rateLimited.failures.retry(rateLimited.claim, "TOKEN_REFRESH_RATE_LIMITED", true, NOW))
                .thenReturn(new FencedReconciliationFailureResult.RetryScheduled(
                        "TOKEN_REFRESH_RATE_LIMITED", 1, NOW.plusSeconds(30), NOW.plusSeconds(30)));
        assertThat(rateLimited.processor.process(rateLimited.claim))
                .isInstanceOf(ReconciliationProcessResult.RetryScheduled.class);
        verify(rateLimited.failures).retry(rateLimited.claim, "TOKEN_REFRESH_RATE_LIMITED", true, NOW);
    }

    @ParameterizedTest
    @MethodSource("unsafeInquiryResults")
    void unsafeAndUnclassifiedInquiryResultsSuspendWithSafeReason(
            BrokerOrderInquiryResult inquiryResult, String expectedReason
    ) {
        Fixture fixture = fixture();
        when(fixture.contexts.prepare(fixture.claim))
                .thenReturn(new ReconciliationContextPreparation.Prepared(context()));
        when(fixture.read.inquire(context())).thenReturn(inquiryResult);
        when(fixture.failures.suspend(fixture.claim, expectedReason, NOW))
                .thenReturn(new FencedReconciliationFailureResult.Suspended(expectedReason));

        assertThat(fixture.processor.process(fixture.claim))
                .isEqualTo(new ReconciliationProcessResult.Suspended(41L, expectedReason));
        verify(fixture.failures).suspend(fixture.claim, expectedReason, NOW);
    }

    private static Stream<org.junit.jupiter.params.provider.Arguments> unsafeInquiryResults() {
        return Stream.of(
                arguments(new BrokerOrderInquiryResult.MissingExternalOrderId(41L), "MISSING_EXTERNAL_ORDER_ID"),
                arguments(new BrokerOrderInquiryResult.InvalidResponse("MALFORMED_JSON", "body", 1),
                        "INVALID_RESPONSE_MALFORMED_JSON"),
                arguments(new BrokerOrderInquiryResult.Unsupported("UNSUPPORTED_CORRECTION", 2),
                        "UNSUPPORTED_UNSUPPORTED_CORRECTION"),
                arguments(new BrokerOrderInquiryResult.BrokerError("1", "E123", 1), "BROKER_ERROR_1_E123"),
                arguments(new BrokerOrderInquiryResult.HttpFailure(400, 1), "HTTP_FAILURE_400"),
                arguments(new BrokerOrderInquiryResult.LocalFailure("CREDENTIAL_KEY_UNAVAILABLE"),
                        "CREDENTIAL_KEY_UNAVAILABLE")
        );
    }

    private static Fixture fixture() {
        var contexts = mock(OrderReconciliationContextTransactionService.class);
        var read = mock(OrderReconciliationReadService.class);
        var apply = mock(OrderReconciliationApplyTransactionService.class);
        var failures = mock(OrderReconciliationFailureTransactionService.class);
        Clock clock = Clock.fixed(NOW, ZoneOffset.UTC);
        ClaimedReconciliationJob claim = new ClaimedReconciliationJob(41L, UUID.randomUUID(), 1L, NOW.plusSeconds(60));
        return new Fixture(new OrderReconciliationProcessor(contexts, read, apply, failures, clock),
                contexts, read, apply, failures, claim);
    }

    private static ReconciliationContext context() {
        return new ReconciliationContext(41L, 7, "demo", "KIS", LocalDate.of(2026, 9, 23), null,
                "123456", "005930", OrderSide.BUY, OrderType.LIMIT, 10L, 70_000L,
                OrderStatus.SUBMITTED, 0L, 0L, null, null);
    }

    private record Fixture(
            OrderReconciliationProcessor processor,
            OrderReconciliationContextTransactionService contexts,
            OrderReconciliationReadService read,
            OrderReconciliationApplyTransactionService apply,
            OrderReconciliationFailureTransactionService failures,
            ClaimedReconciliationJob claim
    ) { }
}
