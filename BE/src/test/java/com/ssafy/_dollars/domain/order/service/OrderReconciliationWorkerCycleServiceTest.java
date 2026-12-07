package com.ssafy._dollars.domain.order.service;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.mockito.InOrder;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayDeque;
import java.util.List;
import java.util.Queue;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class OrderReconciliationWorkerCycleServiceTest {

    private static final Instant NOW = Instant.parse("2026-09-23T00:00:00Z");

    @Test
    void claimsOneAndProcessesImmediatelyBeforeClaimingNext() {
        Fixture fixture = fixture(2);
        ClaimedReconciliationJob first = claim(1L);
        ClaimedReconciliationJob second = claim(2L);
        Queue<List<ClaimedReconciliationJob>> claimResults = new ArrayDeque<>(List.of(List.of(first), List.of(second)));
        when(fixture.claims.claimDue(1, NOW)).thenAnswer(invocation -> claimResults.remove());
        when(fixture.processor.process(first)).thenReturn(new ReconciliationProcessResult.StaleClaim(1L));
        when(fixture.processor.process(second)).thenReturn(new ReconciliationProcessResult.StaleClaim(2L));

        fixture.cycles.runPollingCycle();

        InOrder order = inOrder(fixture.claims, fixture.processor);
        order.verify(fixture.claims).claimDue(1, NOW);
        order.verify(fixture.processor).process(first);
        order.verify(fixture.claims).claimDue(1, NOW);
        order.verify(fixture.processor).process(second);
        assertThat(fixture.meters.get("order.reconciliation.claimed").counter().count()).isEqualTo(2.0);
    }

    @Test
    void emptyQueueStopsWithoutProcessorCall() {
        Fixture fixture = fixture(3);
        when(fixture.claims.claimDue(1, NOW)).thenReturn(List.of());

        fixture.cycles.runPollingCycle();

        verify(fixture.processor, never()).process(org.mockito.ArgumentMatchers.any());
        verify(fixture.claims).claimDue(1, NOW);
    }

    @Test
    void maxClaimsPerTickBoundsWorkEvenWhenMoreJobsAreAvailable() {
        Fixture fixture = fixture(3);
        ClaimedReconciliationJob first = claim(1L);
        ClaimedReconciliationJob second = claim(2L);
        ClaimedReconciliationJob third = claim(3L);
        Queue<List<ClaimedReconciliationJob>> claimResults = new ArrayDeque<>(
                List.of(List.of(first), List.of(second), List.of(third)));
        when(fixture.claims.claimDue(1, NOW)).thenAnswer(invocation -> claimResults.remove());
        when(fixture.processor.process(org.mockito.ArgumentMatchers.any()))
                .thenReturn(new ReconciliationProcessResult.StaleClaim(1L));

        fixture.cycles.runPollingCycle();

        verify(fixture.processor).process(first);
        verify(fixture.processor).process(second);
        verify(fixture.processor).process(third);
        verify(fixture.claims, org.mockito.Mockito.times(3)).claimDue(1, NOW);
    }

    @Test
    void processorExceptionLeavesClaimForLeaseRecoveryAndContinuesNextSlotOutsideTransaction() {
        Fixture fixture = fixture(2);
        ClaimedReconciliationJob first = claim(1L);
        ClaimedReconciliationJob second = claim(2L);
        Queue<List<ClaimedReconciliationJob>> claimResults = new ArrayDeque<>(List.of(List.of(first), List.of(second)));
        when(fixture.claims.claimDue(1, NOW)).thenAnswer(invocation -> claimResults.remove());
        when(fixture.processor.process(first)).thenAnswer(invocation -> {
            assertThat(org.springframework.transaction.support.TransactionSynchronizationManager
                    .isActualTransactionActive()).isFalse();
            throw new IllegalStateException("unexpected processor failure");
        });
        when(fixture.processor.process(second)).thenReturn(new ReconciliationProcessResult.StaleClaim(2L));

        fixture.cycles.runPollingCycle();

        InOrder order = inOrder(fixture.claims, fixture.processor);
        order.verify(fixture.claims).claimDue(1, NOW);
        order.verify(fixture.processor).process(first);
        order.verify(fixture.claims).claimDue(1, NOW);
        order.verify(fixture.processor).process(second);
        assertThat(fixture.meters.get("order.reconciliation.worker.errors").tag("phase", "processor")
                .counter().count()).isEqualTo(1.0);
    }

    @Test
    void rateLimitedResultStopsCurrentPollingCycle() {
        Fixture fixture = fixture(3);
        ClaimedReconciliationJob first = claim(1L);
        when(fixture.claims.claimDue(1, NOW)).thenReturn(List.of(first));
        when(fixture.processor.process(first)).thenReturn(new ReconciliationProcessResult.RetryScheduled(
                1L, 1, "RATE_LIMITED", NOW.plusSeconds(30), NOW.plusSeconds(30)));

        fixture.cycles.runPollingCycle();

        verify(fixture.claims).claimDue(1, NOW);
    }

    @Test
    void maintenanceCyclesAreIndependentAndUseConfiguredBatchSizes() {
        Fixture fixture = fixture(1);
        when(fixture.leaseRecovery.recoverExpiredClaims(7, NOW)).thenReturn(List.of(1L, 2L));
        when(fixture.repair.repairBatch(9, NOW)).thenReturn(List.of(3L));

        fixture.cycles.runLeaseRecoveryCycle();
        fixture.cycles.runRepairCycle();

        verify(fixture.leaseRecovery).recoverExpiredClaims(7, NOW);
        verify(fixture.repair).repairBatch(9, NOW);
        assertThat(fixture.meters.get("order.reconciliation.lease.recovered").counter().count()).isEqualTo(2.0);
        assertThat(fixture.meters.get("order.reconciliation.repair.scheduled").counter().count()).isEqualTo(1.0);
    }

    @Test
    void schedulerPropertiesRejectInvalidIntervalsAndLimits() {
        assertThatThrownBy(() -> properties(Duration.ZERO, Duration.ZERO, 1, 1, 1))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> properties(Duration.ofSeconds(1), Duration.ofSeconds(-1), 1, 1, 1))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> properties(Duration.ofSeconds(1), Duration.ZERO, 0, 1, 1))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> properties(Duration.ofSeconds(1), Duration.ZERO, 1, 0, 1))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> properties(Duration.ofSeconds(1), Duration.ZERO, 1, 1, 0))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new OrderReconciliationSchedulerProperties(false,
                Duration.ofSeconds(1), Duration.ZERO, Duration.ZERO, Duration.ZERO,
                Duration.ofSeconds(30), Duration.ZERO, 1, 1, 1))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new OrderReconciliationSchedulerProperties(false,
                Duration.ofSeconds(1), Duration.ZERO, Duration.ofSeconds(10), Duration.ofSeconds(-1),
                Duration.ofSeconds(30), Duration.ZERO, 1, 1, 1))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new OrderReconciliationSchedulerProperties(false,
                Duration.ofSeconds(1), Duration.ZERO, Duration.ofSeconds(10), Duration.ZERO,
                Duration.ZERO, Duration.ZERO, 1, 1, 1))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new OrderReconciliationSchedulerProperties(false,
                Duration.ofSeconds(1), Duration.ZERO, Duration.ofSeconds(10), Duration.ZERO,
                Duration.ofSeconds(30), Duration.ofSeconds(-1), 1, 1, 1))
                .isInstanceOf(IllegalArgumentException.class);
    }

    private static Fixture fixture(int maxClaims) {
        var claimService = mock(OrderReconciliationClaimService.class);
        var processor = mock(OrderReconciliationProcessor.class);
        var leaseRecovery = mock(OrderReconciliationLeaseRecoveryService.class);
        var repair = mock(OrderReconciliationRepairService.class);
        var meters = new SimpleMeterRegistry();
        var properties = new OrderReconciliationSchedulerProperties(false,
                Duration.ofSeconds(1), Duration.ZERO,
                Duration.ofSeconds(10), Duration.ofSeconds(10),
                Duration.ofSeconds(30), Duration.ofSeconds(15), maxClaims, 7, 9);
        var cycles = new OrderReconciliationWorkerCycleService(claimService, processor, leaseRecovery,
                repair, properties, Clock.fixed(NOW, ZoneOffset.UTC), meters);
        return new Fixture(cycles, claimService, processor, leaseRecovery, repair, meters);
    }

    private static OrderReconciliationSchedulerProperties properties(
            Duration pollDelay, Duration pollInitialDelay, int maxClaims, int recoveryBatch, int repairBatch
    ) {
        return new OrderReconciliationSchedulerProperties(false, pollDelay, pollInitialDelay,
                Duration.ofSeconds(10), Duration.ZERO, Duration.ofSeconds(30), Duration.ZERO,
                maxClaims, recoveryBatch, repairBatch);
    }

    private static ClaimedReconciliationJob claim(Long orderId) {
        return new ClaimedReconciliationJob(orderId, UUID.randomUUID(), 1L, NOW.plusSeconds(120));
    }

    private record Fixture(
            OrderReconciliationWorkerCycleService cycles,
            OrderReconciliationClaimService claims,
            OrderReconciliationProcessor processor,
            OrderReconciliationLeaseRecoveryService leaseRecovery,
            OrderReconciliationRepairService repair,
            SimpleMeterRegistry meters
    ) { }
}
