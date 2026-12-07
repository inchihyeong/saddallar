package com.ssafy._dollars.domain.order.service;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
@ConditionalOnProperty(
        prefix = "ib.kis.order-reconciliation.scheduler",
        name = "enabled",
        havingValue = "true"
)
public class OrderReconciliationScheduler {

    private final OrderReconciliationWorkerCycleService cycleService;

    public OrderReconciliationScheduler(OrderReconciliationWorkerCycleService cycleService) {
        this.cycleService = cycleService;
    }

    @Scheduled(
            fixedDelayString = "${ib.kis.order-reconciliation.scheduler.poll-delay:1s}",
            initialDelayString = "${ib.kis.order-reconciliation.scheduler.poll-initial-delay:5s}",
            scheduler = "orderReconciliationTaskScheduler"
    )
    public void pollDueJobs() {
        cycleService.runPollingCycle();
    }

    @Scheduled(
            fixedDelayString = "${ib.kis.order-reconciliation.scheduler.lease-recovery-delay:10s}",
            initialDelayString = "${ib.kis.order-reconciliation.scheduler.lease-recovery-initial-delay:10s}",
            scheduler = "orderReconciliationTaskScheduler"
    )
    public void recoverExpiredClaims() {
        cycleService.runLeaseRecoveryCycle();
    }

    @Scheduled(
            fixedDelayString = "${ib.kis.order-reconciliation.scheduler.repair-delay:30s}",
            initialDelayString = "${ib.kis.order-reconciliation.scheduler.repair-initial-delay:15s}",
            scheduler = "orderReconciliationTaskScheduler"
    )
    public void repairMissingObligations() {
        cycleService.runRepairCycle();
    }
}
