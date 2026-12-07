package com.ssafy._dollars.domain.order.entity;

import org.junit.jupiter.api.Test;

import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThat;

class OrderLifecycleTimestampTest {

    private static final Instant CREATED_AT = Instant.parse("2026-09-22T00:00:00Z");
    private static final Instant UPDATED_AT = CREATED_AT.plusSeconds(30);

    @Test
    void orderStateMutationUsesExplicitUpdatedAt() {
        Order order = Order.submitting(
                1L,
                2L,
                3L,
                4,
                "demo",
                "KIS",
                "005930",
                "Samsung Electronics",
                OrderSide.BUY,
                OrderType.LIMIT,
                1L,
                100L,
                CREATED_AT
        );

        order.markFailed(UPDATED_AT);

        assertThat(order.getBrokerCanceledQuantity()).isNull();
        assertThat(order.getUpdatedAt()).isEqualTo(UPDATED_AT);
        assertThat(order.getFinalizedAt()).isEqualTo(UPDATED_AT);
        assertThat(order.getStateVersion()).isEqualTo(1L);
    }

    @Test
    void reconciliationJobTriggerUsesExplicitUpdatedAt() {
        OrderReconciliationJob job = OrderReconciliationJob.idleFor(1L, CREATED_AT);

        assertThat(job.trigger(ReconciliationTriggerReason.HTTP_SUBMITTED, UPDATED_AT)).isTrue();

        assertThat(job.getUpdatedAt()).isEqualTo(UPDATED_AT);
        assertThat(job.getLastTriggeredAt()).isEqualTo(UPDATED_AT);
        assertThat(job.getTriggerCount()).isEqualTo(1L);
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
    }

    @Test
    void stoppingReconciliationClearsObligationButPreservesTriggerHistory() {
        OrderReconciliationJob job = OrderReconciliationJob.idleFor(1L, CREATED_AT);
        job.trigger(ReconciliationTriggerReason.HTTP_UNKNOWN, UPDATED_AT);
        Instant lastTriggeredAt = job.getLastTriggeredAt();
        Instant stoppedAt = UPDATED_AT.plusSeconds(30);

        assertThat(job.stopAutomaticReconciliation(stoppedAt)).isTrue();

        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.IDLE);
        assertThat(job.getDirty()).isFalse();
        assertThat(job.getClaimToken()).isNull();
        assertThat(job.getLeaseUntil()).isNull();
        assertThat(job.getNextAttemptAt()).isNull();
        assertThat(job.getBackoffUntil()).isNull();
        assertThat(job.getTriggerCount()).isEqualTo(1L);
        assertThat(job.getLastTriggerReason()).isEqualTo("HTTP_UNKNOWN");
        assertThat(job.getLastTriggeredAt()).isEqualTo(lastTriggeredAt);
        assertThat(job.getUpdatedAt()).isEqualTo(stoppedAt);
        assertThat(job.stopAutomaticReconciliation(stoppedAt.plusSeconds(30))).isFalse();
        assertThat(job.getUpdatedAt()).isEqualTo(stoppedAt);
    }
}
