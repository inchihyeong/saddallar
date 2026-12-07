package com.ssafy._dollars.domain.order.service;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.time.Clock;
import java.util.List;

/** Runs one bounded unit of scheduler work; it deliberately owns no transaction. */
@Slf4j
@Service
public class OrderReconciliationWorkerCycleService {

    private final OrderReconciliationClaimService claimService;
    private final OrderReconciliationProcessor processor;
    private final OrderReconciliationLeaseRecoveryService leaseRecoveryService;
    private final OrderReconciliationRepairService repairService;
    private final OrderReconciliationSchedulerProperties properties;
    private final Clock clock;
    private final MeterRegistry meterRegistry;
    private final Counter claimedCounter;
    private final Counter leaseRecoveredCounter;
    private final Counter repairScheduledCounter;

    public OrderReconciliationWorkerCycleService(
            OrderReconciliationClaimService claimService,
            OrderReconciliationProcessor processor,
            OrderReconciliationLeaseRecoveryService leaseRecoveryService,
            OrderReconciliationRepairService repairService,
            OrderReconciliationSchedulerProperties properties,
            Clock clock,
            MeterRegistry meterRegistry
    ) {
        this.claimService = claimService;
        this.processor = processor;
        this.leaseRecoveryService = leaseRecoveryService;
        this.repairService = repairService;
        this.properties = properties;
        this.clock = clock;
        this.meterRegistry = meterRegistry;
        this.claimedCounter = Counter.builder("order.reconciliation.claimed").register(meterRegistry);
        this.leaseRecoveredCounter = Counter.builder("order.reconciliation.lease.recovered").register(meterRegistry);
        this.repairScheduledCounter = Counter.builder("order.reconciliation.repair.scheduled").register(meterRegistry);
    }

    public void runPollingCycle() {
        for (int slot = 0; slot < properties.maxClaimsPerTick(); slot++) {
            List<ClaimedReconciliationJob> claims;
            try {
                claims = claimService.claimDue(1, clock.instant());
            } catch (RuntimeException exception) {
                recordCycleFailure("polling_claim", exception);
                return;
            }
            if (claims.isEmpty()) {
                return;
            }
            if (claims.size() != 1) {
                recordCycleFailure("polling_claim_contract", new IllegalStateException(
                        "claimDue(1) returned a non-singleton result"));
                return;
            }

            ClaimedReconciliationJob claim = claims.get(0);
            claimedCounter.increment();
            ReconciliationProcessResult result;
            try {
                // Claim one, commit it, and process it immediately before claiming another.
                result = processor.process(claim);
            } catch (RuntimeException exception) {
                recordWorkerFailure(claim, exception);
                // Keep RUNNING/token/lease untouched. Lease recovery is the recovery path.
                continue;
            }
            recordProcessed(claim, result);
            if (isRateLimited(result)) {
                return;
            }
        }
    }

    public void runLeaseRecoveryCycle() {
        try {
            List<Long> recovered = leaseRecoveryService.recoverExpiredClaims(
                    properties.leaseRecoveryBatchSize(), clock.instant());
            leaseRecoveredCounter.increment(recovered.size());
            if (!recovered.isEmpty()) {
                log.atInfo()
                        .addKeyValue("event", "order_reconciliation_lease_recovered")
                        .addKeyValue("count", recovered.size())
                        .log("Expired reconciliation claims recovered");
            }
        } catch (RuntimeException exception) {
            recordCycleFailure("lease_recovery", exception);
        }
    }

    public void runRepairCycle() {
        try {
            List<Long> repaired = repairService.repairBatch(properties.repairBatchSize(), clock.instant());
            repairScheduledCounter.increment(repaired.size());
            if (!repaired.isEmpty()) {
                log.atInfo()
                        .addKeyValue("event", "order_reconciliation_repaired")
                        .addKeyValue("count", repaired.size())
                        .log("Missing reconciliation obligations repaired");
            }
        } catch (RuntimeException exception) {
            recordCycleFailure("repair", exception);
        }
    }

    void recordCycleFailure(String phase, RuntimeException exception) {
        meterRegistry.counter("order.reconciliation.worker.errors", "phase", phase).increment();
        log.atError()
                .addKeyValue("event", "order_reconciliation_worker_failed")
                .addKeyValue("phase", phase)
                .addKeyValue("exceptionType", exception.getClass().getSimpleName())
                .log("Order reconciliation scheduler cycle failed");
    }

    private void recordWorkerFailure(ClaimedReconciliationJob claim, RuntimeException exception) {
        meterRegistry.counter("order.reconciliation.worker.errors", "phase", "processor").increment();
        log.atError()
                .addKeyValue("event", "order_reconciliation_worker_failed")
                .addKeyValue("orderId", claim.orderId())
                .addKeyValue("claimGeneration", claim.claimGeneration())
                .addKeyValue("exceptionType", exception.getClass().getSimpleName())
                .log("Order reconciliation processor failed; lease recovery will reclaim the job");
    }

    private void recordProcessed(ClaimedReconciliationJob claim, ReconciliationProcessResult result) {
        String resultName = resultName(result);
        meterRegistry.counter("order.reconciliation.processed", "result", resultName).increment();
        log.atInfo()
                .addKeyValue("event", "order_reconciliation_processed")
                .addKeyValue("orderId", claim.orderId())
                .addKeyValue("claimGeneration", claim.claimGeneration())
                .addKeyValue("result", resultName)
                .log("Order reconciliation claim processed");
    }

    private static boolean isRateLimited(ReconciliationProcessResult result) {
        if (result instanceof ReconciliationProcessResult.RetryScheduled retry) {
            return "RATE_LIMITED".equals(retry.errorCode())
                    || "TOKEN_REFRESH_RATE_LIMITED".equals(retry.errorCode());
        }
        return false;
    }

    private static String resultName(ReconciliationProcessResult result) {
        if (result instanceof ReconciliationProcessResult.Applied) return "applied";
        if (result instanceof ReconciliationProcessResult.StaleClaim) return "stale_claim";
        if (result instanceof ReconciliationProcessResult.RetryScheduled) return "retry_scheduled";
        if (result instanceof ReconciliationProcessResult.NotFoundDeferred) return "not_found_deferred";
        if (result instanceof ReconciliationProcessResult.Suspended) return "suspended";
        return "unknown";
    }
}
