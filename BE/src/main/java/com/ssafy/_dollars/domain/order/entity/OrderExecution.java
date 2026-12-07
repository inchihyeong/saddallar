package com.ssafy._dollars.domain.order.entity;

import com.ssafy._dollars.global.entity.BaseTimeEntity;
import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;

import java.time.LocalDateTime;
import java.time.Instant;

@Entity
@Table(name = "order_executions")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class OrderExecution extends BaseTimeEntity {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "order_execution_id")
    private Long id;

    @Column(name = "execution_id", nullable = false, unique = true, length = 36)
    private String executionId;

    @Column(name = "approval_id", nullable = false, unique = true, length = 64)
    private String approvalId;

    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Column(name = "account_id", nullable = false)
    private Integer accountId;

    @Column(name = "environment", nullable = false, length = 8)
    private String environment;

    @Column(name = "broker_code", nullable = false, length = 20)
    private String brokerCode;

    @Enumerated(EnumType.STRING)
    @Column(name = "status", nullable = false, length = 32)
    private OrderExecutionStatus status;

    @Column(name = "external_order_id", length = 40)
    private String externalOrderId;

    @Column(name = "failure_code", length = 64)
    private String failureCode;

    @Column(name = "requested_at", nullable = false)
    private LocalDateTime requestedAt;

    @Column(name = "submitted_at")
    private LocalDateTime submittedAt;

    @Column(name = "dispatch_authorized_at")
    private Instant dispatchAuthorizedAt;

    @Column(name = "resolved_at")
    private Instant resolvedAt;

    @Column(name = "resolution_source", length = 32)
    @Enumerated(EnumType.STRING)
    private ResolutionSource resolutionSource;

    @Column(name = "resolution_reason", length = 64)
    private String resolutionReason;

    private OrderExecution(
            String executionId,
            String approvalId,
            Long userId,
            Integer accountId,
            String environment,
            String brokerCode,
            LocalDateTime requestedAt
    ) {
        this.executionId = executionId;
        this.approvalId = approvalId;
        this.userId = userId;
        this.accountId = accountId;
        this.environment = environment;
        this.brokerCode = brokerCode;
        this.requestedAt = requestedAt;
        this.status = OrderExecutionStatus.REQUESTED;
    }

    public static OrderExecution requested(
            String executionId,
            String approvalId,
            Long userId,
            Integer accountId,
            String environment,
            String brokerCode,
            LocalDateTime requestedAt
    ) {
        return new OrderExecution(
                executionId,
                approvalId,
                userId,
                accountId,
                environment,
                brokerCode,
                requestedAt
        );
    }

    public void markExecuting() {
        requireStatus(OrderExecutionStatus.REQUESTED);
        this.status = OrderExecutionStatus.EXECUTING;
    }

    public boolean resolveSubmitted(
            String externalOrderId,
            LocalDateTime submittedAt,
            Instant resolvedAt,
            ResolutionSource source
    ) {
        if (externalOrderId == null || externalOrderId.isBlank()) {
            throw new IllegalArgumentException("externalOrderId must not be blank");
        }
        requireDispatchAuthorized();
        if (this.externalOrderId != null && !this.externalOrderId.equals(externalOrderId)) {
            throw new IllegalStateException("external order id cannot be overwritten");
        }
        if (status == OrderExecutionStatus.SUBMITTED) {
            return false;
        }
        if (status != OrderExecutionStatus.EXECUTING && status != OrderExecutionStatus.UNKNOWN) {
            return false;
        }
        this.externalOrderId = externalOrderId;
        this.failureCode = null;
        if (this.submittedAt == null) {
            this.submittedAt = submittedAt;
        }
        this.status = OrderExecutionStatus.SUBMITTED;
        this.resolvedAt = resolvedAt;
        this.resolutionSource = source;
        this.resolutionReason = "HTTP_SUBMITTED";
        return true;
    }

    public boolean markPreconditionFailed(String failureCode, String reason, Instant resolvedAt) {
        if (dispatchAuthorizedAt != null || status != OrderExecutionStatus.EXECUTING) {
            return false;
        }
        this.failureCode = normalizeFailureCode(failureCode);
        this.status = OrderExecutionStatus.PRECONDITION_FAILED;
        this.resolvedAt = resolvedAt;
        this.resolutionSource = null;
        this.resolutionReason = normalizeFailureCode(reason);
        return true;
    }

    /** Records that dispatch authorization errored before the caller could invoke the external POST. */
    public boolean markDispatchAbortedBeforeExternalCall(String failureCode, Instant resolvedAt) {
        if (dispatchAuthorizedAt == null || status != OrderExecutionStatus.EXECUTING) {
            return false;
        }
        this.failureCode = normalizeFailureCode(failureCode);
        this.status = OrderExecutionStatus.PRECONDITION_FAILED;
        this.resolvedAt = resolvedAt;
        this.resolutionSource = ResolutionSource.RECOVERY;
        this.resolutionReason = normalizeFailureCode(failureCode);
        return true;
    }

    public boolean markBrokerRejected(String failureCode, Instant resolvedAt) {
        requireDispatchAuthorized();
        if (status == OrderExecutionStatus.BROKER_REJECTED) {
            return false;
        }
        if (status != OrderExecutionStatus.EXECUTING && status != OrderExecutionStatus.UNKNOWN) {
            return false;
        }
        this.failureCode = normalizeFailureCode(failureCode);
        this.status = OrderExecutionStatus.BROKER_REJECTED;
        this.resolvedAt = resolvedAt;
        this.resolutionSource = ResolutionSource.HTTP;
        this.resolutionReason = "BROKER_REJECTED";
        return true;
    }

    public boolean markUnknown(String failureCode, Instant resolvedAt) {
        requireDispatchAuthorized();
        if (status == OrderExecutionStatus.UNKNOWN) {
            return false;
        }
        if (status != OrderExecutionStatus.EXECUTING) {
            return false;
        }
        this.failureCode = normalizeFailureCode(failureCode);
        this.status = OrderExecutionStatus.UNKNOWN;
        this.resolvedAt = resolvedAt;
        this.resolutionSource = ResolutionSource.HTTP;
        this.resolutionReason = normalizeFailureCode(failureCode);
        return true;
    }

    private void requireStatus(OrderExecutionStatus expected) {
        if (status != expected) {
            throw new IllegalStateException("execution status must be " + expected);
        }
    }

    private void requireDispatchAuthorized() {
        if (dispatchAuthorizedAt == null) {
            throw new IllegalStateException("dispatch must be authorized before recording a KIS result");
        }
    }

    private static String normalizeFailureCode(String value) {
        if (value == null || value.isBlank()) {
            return "KIS_ORDER_UNKNOWN";
        }
        return value.length() <= 64 ? value : value.substring(0, 64);
    }
}
