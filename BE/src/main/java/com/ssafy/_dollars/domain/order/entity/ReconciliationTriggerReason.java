package com.ssafy._dollars.domain.order.entity;

public enum ReconciliationTriggerReason {
    HTTP_SUBMITTED,
    HTTP_UNKNOWN,
    SETTLE_PROBE,
    FINAL_PROBE,
    REPAIR
}
