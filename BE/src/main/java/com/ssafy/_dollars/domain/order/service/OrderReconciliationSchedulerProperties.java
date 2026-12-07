package com.ssafy._dollars.domain.order.service;

import org.springframework.boot.context.properties.ConfigurationProperties;

import java.time.Duration;
import java.util.Objects;

@ConfigurationProperties(prefix = "ib.kis.order-reconciliation.scheduler")
public record OrderReconciliationSchedulerProperties(
        boolean enabled,
        Duration pollDelay,
        Duration pollInitialDelay,
        Duration leaseRecoveryDelay,
        Duration leaseRecoveryInitialDelay,
        Duration repairDelay,
        Duration repairInitialDelay,
        int maxClaimsPerTick,
        int leaseRecoveryBatchSize,
        int repairBatchSize
) {
    public OrderReconciliationSchedulerProperties {
        pollDelay = positive(pollDelay, "pollDelay");
        pollInitialDelay = nonNegative(pollInitialDelay, "pollInitialDelay");
        leaseRecoveryDelay = positive(leaseRecoveryDelay, "leaseRecoveryDelay");
        leaseRecoveryInitialDelay = nonNegative(leaseRecoveryInitialDelay, "leaseRecoveryInitialDelay");
        repairDelay = positive(repairDelay, "repairDelay");
        repairInitialDelay = nonNegative(repairInitialDelay, "repairInitialDelay");
        if (maxClaimsPerTick < 1 || leaseRecoveryBatchSize < 1 || repairBatchSize < 1) {
            throw new IllegalArgumentException("reconciliation scheduler limits must be at least one");
        }
    }

    private static Duration positive(Duration value, String name) {
        Objects.requireNonNull(value, name);
        if (value.isZero() || value.isNegative()) {
            throw new IllegalArgumentException(name + " must be positive");
        }
        return value;
    }

    private static Duration nonNegative(Duration value, String name) {
        Objects.requireNonNull(value, name);
        if (value.isNegative()) {
            throw new IllegalArgumentException(name + " must not be negative");
        }
        return value;
    }
}
