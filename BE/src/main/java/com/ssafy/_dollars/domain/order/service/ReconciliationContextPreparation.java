package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.reconciliation.ReconciliationContext;

public sealed interface ReconciliationContextPreparation permits
        ReconciliationContextPreparation.Prepared,
        ReconciliationContextPreparation.StaleClaim {

    record Prepared(ReconciliationContext context) implements ReconciliationContextPreparation { }

    record StaleClaim(Long orderId) implements ReconciliationContextPreparation { }
}
