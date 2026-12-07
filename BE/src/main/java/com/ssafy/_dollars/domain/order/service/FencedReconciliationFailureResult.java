package com.ssafy._dollars.domain.order.service;

import java.time.Instant;

public sealed interface FencedReconciliationFailureResult permits
        FencedReconciliationFailureResult.RetryScheduled,
        FencedReconciliationFailureResult.NotFoundDeferred,
        FencedReconciliationFailureResult.Suspended,
        FencedReconciliationFailureResult.StaleClaim {

    record RetryScheduled(String errorCode, int failureCount, Instant retryAt, Instant backoffUntil)
            implements FencedReconciliationFailureResult { }

    record NotFoundDeferred(Instant retryAt) implements FencedReconciliationFailureResult { }

    record Suspended(String reason) implements FencedReconciliationFailureResult { }

    record StaleClaim(Long orderId) implements FencedReconciliationFailureResult { }
}
