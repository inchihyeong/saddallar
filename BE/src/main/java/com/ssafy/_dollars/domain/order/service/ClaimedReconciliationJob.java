package com.ssafy._dollars.domain.order.service;

import java.time.Instant;
import java.util.UUID;

import com.ssafy._dollars.domain.order.entity.ReconciliationTriggerReason;

/** Durable ownership token returned only after the claim transaction commits. */
public record ClaimedReconciliationJob(
        Long orderId,
        UUID claimToken,
        long claimGeneration,
        Instant leaseUntil,
        String claimedTriggerReason
) {
    /** Compatibility constructor for tests/older in-process callers with no reason snapshot. */
    public ClaimedReconciliationJob(Long orderId, UUID claimToken, long claimGeneration, Instant leaseUntil) {
        this(orderId, claimToken, claimGeneration, leaseUntil, null);
    }

    public boolean wasTriggeredBy(ReconciliationTriggerReason reason) {
        return reason != null && reason.name().equals(claimedTriggerReason);
    }
}
