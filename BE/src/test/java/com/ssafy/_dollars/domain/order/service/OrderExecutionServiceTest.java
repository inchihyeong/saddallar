package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.account.coordination.UserKisOperationCoordinator;
import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationException;
import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationFailureReason;
import com.ssafy._dollars.domain.account.service.KisTokenRefreshService;
import com.ssafy._dollars.domain.investment_bank.client.KisOrderClient;
import com.ssafy._dollars.domain.order.dto.response.OrderExecutionResponse;
import com.ssafy._dollars.domain.order.entity.OrderExecutionStatus;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InOrder;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.util.Optional;
import java.util.function.Supplier;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

@ExtendWith(MockitoExtension.class)
class OrderExecutionServiceTest {

    private static final Long USER_ID = 42L;
    private static final String APPROVAL_ID = "approval-1";
    private static final String EXECUTION_ID = "execution-1";

    @Mock
    private OrderExecutionTransactionService transactionService;

    @Mock
    private DispatchAuthorizationTransactionService dispatchAuthorizationService;

    @Mock
    private KisTokenRefreshService tokenRefreshService;

    @Mock
    private KisOrderClient orderClient;

    @Mock
    private UserKisOperationCoordinator coordinator;

    private OrderExecutionService service;

    @BeforeEach
    void setUp() {
        service = new OrderExecutionService(
                transactionService, dispatchAuthorizationService, tokenRefreshService, orderClient, coordinator);
    }

    @Test
    void submitsOnlyAfterAccountValidationAndCommittedAuthorization() {
        given(transactionService.reserve(USER_ID, APPROVAL_ID)).willReturn(reservation());
        given(tokenRefreshService.refresh(USER_ID)).willReturn("access-token");
        given(transactionService.isCurrentAccount(USER_ID, EXECUTION_ID)).willReturn(true);
        given(dispatchAuthorizationService.authorize(EXECUTION_ID)).willReturn(DispatchAuthorizationResult.GRANTED);
        given(coordinator.execute(eq(USER_ID), any())).willAnswer(invocation -> runOperation(invocation.getArgument(1)));
        given(orderClient.placeOrder(any())).willReturn(KisOrderClient.KisOrderResult.submitted("broker-1"));
        given(transactionService.completeHttpResult(eq(EXECUTION_ID), any()))
                .willReturn(response(OrderExecutionStatus.SUBMITTED));

        OrderExecutionResponse result = service.execute(USER_ID, APPROVAL_ID);

        assertThat(result.status()).isEqualTo(OrderExecutionStatus.SUBMITTED);
        InOrder order = inOrder(transactionService, dispatchAuthorizationService, orderClient);
        order.verify(transactionService).isCurrentAccount(USER_ID, EXECUTION_ID);
        order.verify(dispatchAuthorizationService).authorize(EXECUTION_ID);
        order.verify(orderClient).placeOrder(any(KisOrderClient.KisOrderRequest.class));
        order.verify(transactionService).completeHttpResult(eq(EXECUTION_ID), any());
    }

    @Test
    void existingExecutionIsIdempotentAndDoesNotCallKis() {
        given(transactionService.reserve(USER_ID, APPROVAL_ID))
                .willReturn(OrderExecutionReservation.existing(response(OrderExecutionStatus.SUBMITTED)));

        assertThat(service.execute(USER_ID, APPROVAL_ID).status()).isEqualTo(OrderExecutionStatus.SUBMITTED);

        verifyNoExternalCall();
    }

    @Test
    void tokenFailureIsPreconditionFailureAndNeverAuthorizesDispatch() {
        given(transactionService.reserve(USER_ID, APPROVAL_ID)).willReturn(reservation());
        given(tokenRefreshService.refresh(USER_ID)).willThrow(new IllegalStateException("not asserted"));
        given(transactionService.failPrecondition(EXECUTION_ID, "TOKEN_ACQUISITION_FAILED"))
                .willReturn(response(OrderExecutionStatus.REJECTED));

        assertThat(service.execute(USER_ID, APPROVAL_ID).status()).isEqualTo(OrderExecutionStatus.REJECTED);

        verify(dispatchAuthorizationService, never()).authorize(any());
        verify(orderClient, never()).placeOrder(any());
    }

    @Test
    void accountChangedAfterReserveFailsBeforeDispatchAuthorization() {
        given(transactionService.reserve(USER_ID, APPROVAL_ID)).willReturn(reservation());
        given(tokenRefreshService.refresh(USER_ID)).willReturn("access-token");
        given(transactionService.isCurrentAccount(USER_ID, EXECUTION_ID)).willReturn(false);
        given(coordinator.execute(eq(USER_ID), any())).willAnswer(invocation -> runOperation(invocation.getArgument(1)));
        given(transactionService.failPrecondition(EXECUTION_ID, "ACCOUNT_NOT_AVAILABLE"))
                .willReturn(response(OrderExecutionStatus.REJECTED));

        service.execute(USER_ID, APPROVAL_ID);

        verify(dispatchAuthorizationService, never()).authorize(any());
        verify(orderClient, never()).placeOrder(any());
    }

    @Test
    void deniedAuthorizationDoesNotCallKisAndReturnsCurrentExecution() {
        given(transactionService.reserve(USER_ID, APPROVAL_ID)).willReturn(reservation());
        given(tokenRefreshService.refresh(USER_ID)).willReturn("access-token");
        given(transactionService.isCurrentAccount(USER_ID, EXECUTION_ID)).willReturn(true);
        given(dispatchAuthorizationService.authorize(EXECUTION_ID)).willReturn(DispatchAuthorizationResult.DENIED);
        given(coordinator.execute(eq(USER_ID), any())).willAnswer(invocation -> runOperation(invocation.getArgument(1)));
        given(transactionService.currentResponse(EXECUTION_ID)).willReturn(response(OrderExecutionStatus.EXECUTING));

        assertThat(service.execute(USER_ID, APPROVAL_ID).status()).isEqualTo(OrderExecutionStatus.EXECUTING);

        verify(orderClient, never()).placeOrder(any());
        verify(transactionService, never()).completeHttpResult(any(), any());
    }

    @Test
    void casExceptionNeverCallsKisAndResolvesAsPreconditionFailure() {
        given(transactionService.reserve(USER_ID, APPROVAL_ID)).willReturn(reservation());
        given(tokenRefreshService.refresh(USER_ID)).willReturn("access-token");
        given(transactionService.isCurrentAccount(USER_ID, EXECUTION_ID)).willReturn(true);
        given(dispatchAuthorizationService.authorize(EXECUTION_ID)).willThrow(new IllegalStateException());
        given(coordinator.execute(eq(USER_ID), any())).willAnswer(invocation -> runOperation(invocation.getArgument(1)));
        given(transactionService.resolveAuthorizationFailure(EXECUTION_ID))
                .willReturn(response(OrderExecutionStatus.REJECTED));

        assertThat(service.execute(USER_ID, APPROVAL_ID).status()).isEqualTo(OrderExecutionStatus.REJECTED);

        verify(orderClient, never()).placeOrder(any());
        verify(transactionService).resolveAuthorizationFailure(EXECUTION_ID);
    }

    @Test
    void ambiguousClientFailureAfterAuthorizationIsNeverRetried() {
        given(transactionService.reserve(USER_ID, APPROVAL_ID)).willReturn(reservation());
        given(tokenRefreshService.refresh(USER_ID)).willReturn("access-token");
        given(transactionService.isCurrentAccount(USER_ID, EXECUTION_ID)).willReturn(true);
        given(dispatchAuthorizationService.authorize(EXECUTION_ID)).willReturn(DispatchAuthorizationResult.GRANTED);
        given(coordinator.execute(eq(USER_ID), any())).willAnswer(invocation -> runOperation(invocation.getArgument(1)));
        given(orderClient.placeOrder(any())).willThrow(new RuntimeException("timeout"));
        given(transactionService.completeHttpResult(eq(EXECUTION_ID), any()))
                .willReturn(response(OrderExecutionStatus.UNKNOWN));

        assertThat(service.execute(USER_ID, APPROVAL_ID).status()).isEqualTo(OrderExecutionStatus.UNKNOWN);

        verify(orderClient).placeOrder(any());
        verify(transactionService).completeHttpResult(eq(EXECUTION_ID), any());
    }

    @Test
    void coordinationUnavailableIsPreconditionFailureWithoutCas() {
        given(transactionService.reserve(USER_ID, APPROVAL_ID)).willReturn(reservation());
        given(tokenRefreshService.refresh(USER_ID)).willReturn("access-token");
        given(coordinator.execute(eq(USER_ID), any())).willReturn(Optional.empty());
        given(transactionService.failPrecondition(EXECUTION_ID, "ORDER_COORDINATION_UNAVAILABLE"))
                .willReturn(response(OrderExecutionStatus.REJECTED));

        service.execute(USER_ID, APPROVAL_ID);

        verify(dispatchAuthorizationService, never()).authorize(any());
        verify(orderClient, never()).placeOrder(any());
    }

    @Test
    void coordinationExceptionBeforeAuthorizationIsPreconditionFailure() {
        given(transactionService.reserve(USER_ID, APPROVAL_ID)).willReturn(reservation());
        given(tokenRefreshService.refresh(USER_ID)).willReturn("access-token");
        given(coordinator.execute(eq(USER_ID), any())).willThrow(
                new UserKisCoordinationException(UserKisCoordinationFailureReason.DATABASE_UNAVAILABLE, null));
        given(transactionService.failPrecondition(EXECUTION_ID, "ORDER_COORDINATION_UNAVAILABLE"))
                .willReturn(response(OrderExecutionStatus.REJECTED));

        assertThat(service.execute(USER_ID, APPROVAL_ID).status()).isEqualTo(OrderExecutionStatus.REJECTED);

        verify(dispatchAuthorizationService, never()).authorize(any());
        verify(orderClient, never()).placeOrder(any());
    }

    private void verifyNoExternalCall() {
        verifyNoInteractions(tokenRefreshService, dispatchAuthorizationService, orderClient, coordinator);
    }

    @SuppressWarnings("unchecked")
    private static <T> Optional<T> runOperation(Object argument) {
        return Optional.ofNullable(((Supplier<T>) argument).get());
    }

    private OrderExecutionReservation reservation() {
        return new OrderExecutionReservation(response(OrderExecutionStatus.EXECUTING), true, EXECUTION_ID,
                new KisOrderClient.KisOrderRequest(
                        "demo", null, "app-key", "secret-key", "01234567", "01",
                        "005930", com.ssafy._dollars.domain.order.entity.OrderSide.BUY,
                        1, com.ssafy._dollars.domain.order.entity.OrderType.LIMIT, 100L));
    }

    private OrderExecutionResponse response(OrderExecutionStatus status) {
        return new OrderExecutionResponse(APPROVAL_ID, EXECUTION_ID, status,
                status == OrderExecutionStatus.SUBMITTED ? "broker-1" : null, null);
    }
}
