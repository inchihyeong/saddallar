package com.ssafy._dollars.domain.order.reconciliation;

public sealed interface SnapshotValidationResult permits
        SnapshotValidationResult.Valid,
        SnapshotValidationResult.Discrepancy,
        SnapshotValidationResult.Unsupported,
        SnapshotValidationResult.InvalidSnapshot {

    record Valid(BrokerOrderSnapshot snapshot) implements SnapshotValidationResult { }

    record Discrepancy(SnapshotDiscrepancyEvidence evidence) implements SnapshotValidationResult { }

    record Unsupported(String code) implements SnapshotValidationResult { }

    record InvalidSnapshot(String code, String field) implements SnapshotValidationResult { }
}
