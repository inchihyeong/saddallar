package com.ssafy._dollars.domain.order.reconciliation;

public sealed interface OrderSnapshotInterpretationResult permits
        OrderSnapshotInterpretationResult.Interpreted,
        OrderSnapshotInterpretationResult.Discrepancy,
        OrderSnapshotInterpretationResult.Unsupported,
        OrderSnapshotInterpretationResult.InvalidSnapshot {

    record Interpreted(OrderSnapshotInterpretation interpretation) implements OrderSnapshotInterpretationResult { }

    record Discrepancy(SnapshotDiscrepancyEvidence evidence) implements OrderSnapshotInterpretationResult { }

    record Unsupported(String code) implements OrderSnapshotInterpretationResult { }

    record InvalidSnapshot(String code, String field) implements OrderSnapshotInterpretationResult { }
}
