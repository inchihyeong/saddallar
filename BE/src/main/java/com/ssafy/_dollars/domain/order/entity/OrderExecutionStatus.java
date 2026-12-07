package com.ssafy._dollars.domain.order.entity;

public enum OrderExecutionStatus {
    REQUESTED,
    EXECUTING,
    SUBMITTED,
    PRECONDITION_FAILED,
    BROKER_REJECTED,
    REJECTED,
    UNKNOWN
}
