package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.investment_bank.client.BrokerOrderInquiryResult;
import com.ssafy._dollars.domain.order.reconciliation.OrderReconciliationApplyResult;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.time.Clock;
import java.time.Instant;
import java.util.Objects;

/** Orchestrates one claim without owning a transaction and without enabling a polling loop. */
@Service
public class OrderReconciliationProcessor {

    private final OrderReconciliationContextTransactionService contextService;
    private final OrderReconciliationReadService readService;
    private final OrderReconciliationApplyTransactionService applyService;
    private final OrderReconciliationFailureTransactionService failureService;
    private final Clock clock;

    public OrderReconciliationProcessor(
            OrderReconciliationContextTransactionService contextService,
            OrderReconciliationReadService readService,
            OrderReconciliationApplyTransactionService applyService,
            OrderReconciliationFailureTransactionService failureService,
            Clock clock
    ) {
        this.contextService = contextService;
        this.readService = readService;
        this.applyService = applyService;
        this.failureService = failureService;
        this.clock = clock;
    }

    public ReconciliationProcessResult process(ClaimedReconciliationJob claim) {
        Objects.requireNonNull(claim, "claim");
        ReconciliationContextPreparation preparation = contextService.prepare(claim);
        if (preparation instanceof ReconciliationContextPreparation.StaleClaim stale) {
            return new ReconciliationProcessResult.StaleClaim(stale.orderId());
        }

        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("KIS inquiry must not run inside a database transaction");
        }
        var context = ((ReconciliationContextPreparation.Prepared) preparation).context();
        // No transaction spans this network call. Unexpected programming/runtime failures propagate,
        // leaving lease recovery as the safety net rather than misclassifying them as broker failures.
        BrokerOrderInquiryResult result = readService.inquire(context);
        Instant completedAt = clock.instant();

        if (result instanceof BrokerOrderInquiryResult.Found found) {
            OrderReconciliationApplyResult applied = applyService.applySnapshot(claim, found.snapshot(), completedAt);
            if (applied instanceof OrderReconciliationApplyResult.StaleClaim stale) {
                return new ReconciliationProcessResult.StaleClaim(stale.orderId());
            }
            if (applied instanceof OrderReconciliationApplyResult.SuspendedDiscrepancy discrepancy) {
                return new ReconciliationProcessResult.Suspended(discrepancy.orderId(), discrepancy.code());
            }
            if (applied instanceof OrderReconciliationApplyResult.SuspendedUnsupported unsupported) {
                return new ReconciliationProcessResult.Suspended(unsupported.orderId(), unsupported.code());
            }
            return new ReconciliationProcessResult.Applied(applied);
        }
        if (result instanceof BrokerOrderInquiryResult.NotFound) {
            return fromFailure(claim, failureService.deferNotFound(claim, completedAt));
        }
        if (result instanceof BrokerOrderInquiryResult.TransportFailure) {
            return fromFailure(claim, failureService.retry(claim, "TRANSPORT_FAILURE", false, completedAt));
        }
        if (result instanceof BrokerOrderInquiryResult.RateLimited) {
            return fromFailure(claim, failureService.retry(claim, "RATE_LIMITED", true, completedAt));
        }
        if (result instanceof BrokerOrderInquiryResult.Unauthorized) {
            return fromFailure(claim, failureService.retry(claim, "UNAUTHORIZED", false, completedAt));
        }
        if (result instanceof BrokerOrderInquiryResult.MissingExternalOrderId) {
            return fromFailure(claim, failureService.suspend(claim, "MISSING_EXTERNAL_ORDER_ID", completedAt));
        }
        if (result instanceof BrokerOrderInquiryResult.InvalidResponse invalid) {
            return fromFailure(claim, failureService.suspend(
                    claim, codeWithDetail("INVALID_RESPONSE", invalid.code()), completedAt));
        }
        if (result instanceof BrokerOrderInquiryResult.Unsupported unsupported) {
            return fromFailure(claim, failureService.suspend(
                    claim, codeWithDetail("UNSUPPORTED", unsupported.code()), completedAt));
        }
        if (result instanceof BrokerOrderInquiryResult.BrokerError brokerError) {
            return fromFailure(claim, codeWithDetail("BROKER_ERROR",
                    brokerError.returnCode() + "_" + brokerError.messageCode()), completedAt);
        }
        if (result instanceof BrokerOrderInquiryResult.HttpFailure httpFailure) {
            return fromFailure(claim, failureService.suspend(claim,
                    httpFailure.httpStatus() == null ? "HTTP_FAILURE" : "HTTP_FAILURE_" + httpFailure.httpStatus(),
                    completedAt));
        }
        BrokerOrderInquiryResult.LocalFailure localFailure = (BrokerOrderInquiryResult.LocalFailure) result;
        return switchLocalFailure(claim, localFailure, completedAt);
    }

    private ReconciliationProcessResult switchLocalFailure(
            ClaimedReconciliationJob claim, BrokerOrderInquiryResult.LocalFailure failure, Instant now
    ) {
        return switch (failure.code()) {
            case "TOKEN_REFRESH_UNAVAILABLE" -> fromFailure(
                    claim, failureService.retry(claim, failure.code(), false, now));
            case "TOKEN_REFRESH_RATE_LIMITED" -> fromFailure(
                    claim, failureService.retry(claim, failure.code(), true, now));
            case "ACCOUNT_NOT_AVAILABLE", "ACCOUNT_ENVIRONMENT_MISMATCH", "ACCOUNT_CREDENTIALS_UNAVAILABLE",
                    "CREDENTIALS_UNAVAILABLE", "CREDENTIAL_FORMAT_UNSUPPORTED", "CREDENTIAL_KEY_UNAVAILABLE" ->
                    fromFailure(claim, failureService.suspend(claim, failure.code(), now));
            default -> fromFailure(claim, failureService.suspend(claim, failure.code(), now));
        };
    }

    private ReconciliationProcessResult fromFailure(
            ClaimedReconciliationJob claim, FencedReconciliationFailureResult result
    ) {
        if (result instanceof FencedReconciliationFailureResult.StaleClaim stale) {
            return new ReconciliationProcessResult.StaleClaim(stale.orderId());
        }
        if (result instanceof FencedReconciliationFailureResult.RetryScheduled retry) {
            return new ReconciliationProcessResult.RetryScheduled(claim.orderId(), retry.failureCount(),
                    retry.errorCode(), retry.retryAt(), retry.backoffUntil());
        }
        if (result instanceof FencedReconciliationFailureResult.NotFoundDeferred deferred) {
            return new ReconciliationProcessResult.NotFoundDeferred(claim.orderId(), deferred.retryAt());
        }
        FencedReconciliationFailureResult.Suspended suspended =
                (FencedReconciliationFailureResult.Suspended) result;
        return new ReconciliationProcessResult.Suspended(claim.orderId(), suspended.reason());
    }

    private ReconciliationProcessResult fromFailure(
            ClaimedReconciliationJob claim, String reason, Instant now
    ) {
        return fromFailure(claim, failureService.suspend(claim, reason, now));
    }

    private static String codeWithDetail(String prefix, String detail) {
        if (detail == null || detail.isBlank()) {
            return prefix;
        }
        return prefix + "_" + detail;
    }
}
