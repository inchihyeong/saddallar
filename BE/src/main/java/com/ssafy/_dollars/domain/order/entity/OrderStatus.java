package com.ssafy._dollars.domain.order.entity;

public enum OrderStatus {
    SUBMITTING,
    SUBMITTED,
    PARTIALLY_FILLED,
    FILLED,
    CANCELED,
    REJECTED,
    FAILED,
    UNKNOWN
}
