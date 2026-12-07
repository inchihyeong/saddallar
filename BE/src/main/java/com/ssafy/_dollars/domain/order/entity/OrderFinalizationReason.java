package com.ssafy._dollars.domain.order.entity;

public enum OrderFinalizationReason {
    NO_EXTERNAL_CALL,
    BROKER_REJECTED,
    BROKER_SNAPSHOT_STABLE,
    LEGACY_UNVERIFIABLE,
    OPERATOR_CONFIRMED
}
