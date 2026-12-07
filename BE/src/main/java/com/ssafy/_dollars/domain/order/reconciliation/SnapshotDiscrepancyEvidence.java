package com.ssafy._dollars.domain.order.reconciliation;

/** Safe, serializable evidence. Values must be normalized business fields, never credentials/account numbers. */
public record SnapshotDiscrepancyEvidence(String code, String field, String expected, String actual) {
}
