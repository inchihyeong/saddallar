package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.reconciliation.OrderReconciliationApplyResult;

import java.time.Instant;

public sealed interface ReconciliationProcessResult permits
        ReconciliationProcessResult.Applied,
        ReconciliationProcessResult.StaleClaim,
        ReconciliationProcessResult.RetryScheduled,
        ReconciliationProcessResult.NotFoundDeferred,
        ReconciliationProcessResult.Suspended {

    record Applied(OrderReconciliationApplyResult result) implements ReconciliationProcessResult { }

    record StaleClaim(Long orderId) implements ReconciliationProcessResult { }

    record RetryScheduled(Long orderId, int failureCount, String errorCode, Instant retryAt, Instant backoffUntil)
            implements ReconciliationProcessResult { }

    record NotFoundDeferred(Long orderId, Instant retryAt) implements ReconciliationProcessResult { }

    record Suspended(Long orderId, String reason) implements ReconciliationProcessResult { }
}
