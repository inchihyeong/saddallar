package com.ssafy._dollars.domain.order.dto.response;

import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.entity.OrderExecutionStatus;

public record OrderExecutionResponse(
        String approvalId,
        String executionId,
        OrderExecutionStatus status,
        String externalOrderId,
        String failureCode
) {

    public static OrderExecutionResponse from(OrderExecution execution) {
        return new OrderExecutionResponse(
                execution.getApprovalId(),
                execution.getExecutionId(),
                apiStatus(execution.getStatus()),
                execution.getExternalOrderId(),
                execution.getFailureCode()
        );
    }

    private static OrderExecutionStatus apiStatus(OrderExecutionStatus status) {
        // Keep the existing FE contract while the database/domain retain precise failure sources.
        return switch (status) {
            case PRECONDITION_FAILED, BROKER_REJECTED -> OrderExecutionStatus.REJECTED;
            default -> status;
        };
    }
}
