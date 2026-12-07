package com.ssafy._dollars.domain.order.entity;

import com.ssafy._dollars.domain.order.reconciliation.OrderSnapshotInterpretation;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class OrderReconciliationDomainTest {

    private static final Instant NOW = Instant.parse("2026-09-22T12:00:00Z");

    @Test
    void claimAndDirtyTriggerPreserveFencingIdentityUntilCompletion() {
        OrderReconciliationJob job = OrderReconciliationJob.idleFor(55L, NOW);
        job.trigger(ReconciliationTriggerReason.HTTP_SUBMITTED, NOW);
        UUID token = UUID.randomUUID();
        Instant leaseUntil = NOW.plusSeconds(120);

        job.claim(token, leaseUntil, NOW.plusSeconds(1));
        long generation = job.getClaimGeneration();
        job.trigger(ReconciliationTriggerReason.HTTP_UNKNOWN, NOW.plusSeconds(2));

        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.RUNNING);
        assertThat(job.getDirty()).isTrue();
        assertThat(job.getClaimToken()).isEqualTo(token);
        assertThat(job.getClaimGeneration()).isEqualTo(generation);
        assertThat(job.getLeaseUntil()).isEqualTo(leaseUntil);

        job.completeClaim(token, NOW.plusSeconds(3));

        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(job.getDirty()).isFalse();
        assertThat(job.getClaimToken()).isNull();
        assertThat(job.getLeaseUntil()).isNull();
        assertThat(job.getNextAttemptAt()).isEqualTo(NOW.plusSeconds(3));
    }

    @Test
    void jobClaimRejectsNonPendingAndStaleCompletion() {
        OrderReconciliationJob job = OrderReconciliationJob.idleFor(55L, NOW);
        assertThatThrownBy(() -> job.claim(UUID.randomUUID(), NOW.plusSeconds(1), NOW))
                .isInstanceOf(IllegalStateException.class);
        job.trigger(ReconciliationTriggerReason.HTTP_SUBMITTED, NOW);
        UUID token = UUID.randomUUID();
        job.claim(token, NOW.plusSeconds(120), NOW);

        assertThatThrownBy(() -> job.completeClaim(UUID.randomUUID(), NOW.plusSeconds(1)))
                .isInstanceOf(IllegalStateException.class);
    }

    @Test
    void applyingSnapshotIncrementsUserVisibleVersionOnceAndScaleOnlyIsIdempotent() {
        Order order = Order.submitting(1L, 2L, 3L, 7, "real", "KIS", "005930", "Samsung",
                OrderSide.BUY, OrderType.LIMIT, 10L, 70_000L, NOW);
        OrderSnapshotInterpretation first = new OrderSnapshotInterpretation(
                OrderStatus.PARTIALLY_FILLED, 3, 210_000, new BigDecimal("70000.0"),
                7, null, null, LocalDate.of(2026, 9, 22));

        assertThat(order.applyReconciliation(first, NOW.plusSeconds(1))).isTrue();
        assertThat(order.getStateVersion()).isEqualTo(1L);
        assertThat(order.getStatus()).isEqualTo(OrderStatus.PARTIALLY_FILLED);
        assertThat(order.getFinalizedAt()).isNull();
        assertThat(order.getFinalizationReason()).isNull();

        OrderSnapshotInterpretation same = new OrderSnapshotInterpretation(
                OrderStatus.PARTIALLY_FILLED, 3, 210_000, new BigDecimal("70000.00"),
                7, null, null, LocalDate.of(2026, 9, 22));
        assertThat(order.applyReconciliation(same, NOW.plusSeconds(2))).isFalse();
        assertThat(order.getStateVersion()).isEqualTo(1L);
        assertThat(order.getLastReconciledAt()).isEqualTo(NOW.plusSeconds(2));
        assertThat(order.getAverageFillPrice()).isEqualByComparingTo("70000.00");
    }

    @Test
    void nullCanceledQuantityPreservesExistingBrokerFact() {
        Order order = Order.submitting(1L, 2L, 3L, 7, "real", "KIS", "005930", "Samsung",
                OrderSide.BUY, OrderType.LIMIT, 10L, 70_000L, NOW);
        OrderSnapshotInterpretation canceled = new OrderSnapshotInterpretation(
                OrderStatus.CANCELED, 3, 210_000, new BigDecimal("70000"),
                0, 7L, null, LocalDate.of(2026, 9, 22));
        order.applyReconciliation(canceled, NOW.plusSeconds(1));
        OrderSnapshotInterpretation laterUnknownCancel = new OrderSnapshotInterpretation(
                OrderStatus.CANCELED, 3, 210_000, new BigDecimal("70000"),
                0, null, null, LocalDate.of(2026, 9, 22));

        assertThat(order.applyReconciliation(laterUnknownCancel, NOW.plusSeconds(2))).isFalse();
        assertThat(order.getBrokerCanceledQuantity()).isEqualTo(7L);
        assertThat(order.getStateVersion()).isEqualTo(1L);
    }
}
