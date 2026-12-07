package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderReconciliationJob;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.ReconciliationTriggerReason;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.time.Instant;
import java.util.Objects;

/** Decides the durable follow-up obligation after one valid broker snapshot. */
@Component
public class OrderReconciliationCompletionPolicy {

    private final Duration settleProbeDelay;
    private final int settleProbeMaxCount;
    private final Duration finalProbeDelay;

    public OrderReconciliationCompletionPolicy(
            @Value("${ib.kis.order-reconciliation.settle-probe-delay:2s}") Duration settleProbeDelay,
            @Value("${ib.kis.order-reconciliation.settle-probe-max-count:2}") int settleProbeMaxCount,
            @Value("${ib.kis.order-reconciliation.final-probe-delay:5s}") Duration finalProbeDelay
    ) {
        this.settleProbeDelay = positive(settleProbeDelay, "settle probe delay");
        this.finalProbeDelay = positive(finalProbeDelay, "final probe delay");
        if (settleProbeMaxCount < 1) {
            throw new IllegalArgumentException("settle probe max count must be at least one");
        }
        this.settleProbeMaxCount = settleProbeMaxCount;
    }

    public void completeValidRead(
            OrderReconciliationJob job,
            Order order,
            ClaimedReconciliationJob claim,
            OrderStatus previousStatus,
            boolean brokerProgression,
            Instant now
    ) {
        Objects.requireNonNull(job, "job");
        Objects.requireNonNull(order, "order");
        Objects.requireNonNull(claim, "claim");
        Objects.requireNonNull(previousStatus, "previousStatus");
        Objects.requireNonNull(now, "now");

        if (brokerProgression) {
            job.resetSettleProbeCount(claim.claimToken(), now);
        }

        if (Boolean.TRUE.equals(job.getDirty())) {
            job.completeAfterDirtyTrigger(claim.claimToken(), now);
            return;
        }

        boolean settleProbe = claim.wasTriggeredBy(ReconciliationTriggerReason.SETTLE_PROBE);
        boolean finalProbe = claim.wasTriggeredBy(ReconciliationTriggerReason.FINAL_PROBE);
        boolean terminal = isTerminal(order.getStatus());
        boolean terminalUnfinalized = terminal && order.getFinalizedAt() == null;

        if (settleProbe && !brokerProgression) {
            int settleCount = job.incrementSettleProbeCount(claim.claimToken(), now);
            if (settleCount < settleProbeMaxCount) {
                job.scheduleProbe(claim.claimToken(), ReconciliationTriggerReason.SETTLE_PROBE,
                        now.plus(settleProbeDelay), now);
                return;
            }
            job.resetSettleProbeCount(claim.claimToken(), now);
        }

        if (terminalUnfinalized) {
            boolean stableFinalProbe = finalProbe
                    && previousStatus == order.getStatus()
                    && isTerminal(previousStatus)
                    && !brokerProgression
                    && !Boolean.TRUE.equals(job.getDirty());
            if (stableFinalProbe) {
                order.finalizeStableBrokerSnapshot(now);
                job.completeWithoutObligation(claim.claimToken(), now);
                return;
            }
            job.scheduleProbe(claim.claimToken(), ReconciliationTriggerReason.FINAL_PROBE,
                    now.plus(finalProbeDelay), now);
            return;
        }

        job.completeWithoutObligation(claim.claimToken(), now);
    }

    private static boolean isTerminal(OrderStatus status) {
        return status == OrderStatus.FILLED || status == OrderStatus.CANCELED;
    }

    private static Duration positive(Duration value, String name) {
        if (value == null || value.isZero() || value.isNegative()) {
            throw new IllegalArgumentException(name + " must be positive");
        }
        return value;
    }
}
