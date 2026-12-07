package com.ssafy._dollars.domain.order.entity;

import com.ssafy._dollars.domain.order.reconciliation.OrderSnapshotInterpretation;
import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import jakarta.persistence.Version;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.util.Objects;

@Entity
@Table(name = "orders")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class Order {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "order_id")
    private Long id;

    @Column(name = "order_approval_id", nullable = false, unique = true)
    private Long orderApprovalId;

    @Column(name = "order_execution_id", nullable = false, unique = true)
    private Long orderExecutionId;

    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Column(name = "account_id", nullable = false)
    private Integer accountId;

    // Values intentionally follow the existing lower-case API/database convention: real / demo.
    @Column(name = "environment", nullable = false, length = 8)
    private String environment;

    @Column(name = "broker_code", nullable = false, length = 20)
    private String brokerCode;

    @Column(name = "trade_date")
    private LocalDate tradeDate;

    @Column(name = "external_order_id", length = 40)
    private String externalOrderId;

    @Column(name = "symbol", nullable = false, length = 20)
    private String symbol;

    @Column(name = "stock_name", nullable = false, length = 50)
    private String stockName;

    @Enumerated(EnumType.STRING)
    @Column(name = "side", nullable = false, length = 8)
    private OrderSide side;

    @Enumerated(EnumType.STRING)
    @Column(name = "order_type", nullable = false, length = 8)
    private OrderType orderType;

    @Column(name = "requested_quantity", nullable = false)
    private Long requestedQuantity;

    @Column(name = "requested_price")
    private Long requestedPrice;

    @Column(name = "filled_quantity", nullable = false)
    private Long filledQuantity;

    @Column(name = "filled_notional", nullable = false)
    private Long filledNotional;

    @Column(name = "average_fill_price", precision = 24, scale = 4)
    private BigDecimal averageFillPrice;

    @Column(name = "broker_remaining_quantity")
    private Long brokerRemainingQuantity;

    @Column(name = "broker_canceled_quantity")
    private Long brokerCanceledQuantity;

    @Enumerated(EnumType.STRING)
    @Column(name = "status", nullable = false, length = 24)
    private OrderStatus status;

    @Column(name = "state_version", nullable = false)
    private Long stateVersion;

    @Version
    @Column(name = "jpa_version", nullable = false)
    private Long jpaVersion;

    @Column(name = "submitted_at")
    private Instant submittedAt;

    @Column(name = "filled_at")
    private Instant filledAt;

    @Column(name = "fill_confirmed_at")
    private Instant fillConfirmedAt;

    @Column(name = "canceled_at")
    private Instant canceledAt;

    @Column(name = "last_reconciled_at")
    private Instant lastReconciledAt;

    @Column(name = "finalized_at")
    private Instant finalizedAt;

    @Enumerated(EnumType.STRING)
    @Column(name = "finalization_reason", length = 32)
    private OrderFinalizationReason finalizationReason;

    @Column(name = "notification_baselined_at")
    private Instant notificationBaselinedAt;

    @Column(name = "created_at", nullable = false, updatable = false)
    private Instant createdAt;

    @Column(name = "updated_at", nullable = false)
    private Instant updatedAt;

    public static Order submitting(
            Long orderApprovalId,
            Long orderExecutionId,
            Long userId,
            Integer accountId,
            String environment,
            String brokerCode,
            String symbol,
            String stockName,
            OrderSide side,
            OrderType orderType,
            Long requestedQuantity,
            Long requestedPrice,
            Instant now
    ) {
        Order order = new Order();
        order.orderApprovalId = orderApprovalId;
        order.orderExecutionId = orderExecutionId;
        order.userId = userId;
        order.accountId = accountId;
        order.environment = environment;
        order.brokerCode = brokerCode;
        order.symbol = symbol;
        order.stockName = stockName;
        order.side = side;
        order.orderType = orderType;
        order.requestedQuantity = requestedQuantity;
        order.requestedPrice = requestedPrice;
        order.filledQuantity = 0L;
        order.filledNotional = 0L;
        order.brokerRemainingQuantity = null;
        order.brokerCanceledQuantity = null;
        order.status = OrderStatus.SUBMITTING;
        order.stateVersion = 0L;
        order.finalizedAt = null;
        order.finalizationReason = null;
        order.notificationBaselinedAt = now;
        order.createdAt = now;
        order.updatedAt = now;
        return order;
    }

    public void markSubmitted(String externalOrderId, Instant now) {
        boolean changed = attachExternalOrderId(externalOrderId);
        if (submittedAt == null) {
            submittedAt = now;
            changed = true;
        }
        if (status == OrderStatus.SUBMITTING || status == OrderStatus.UNKNOWN) {
            status = OrderStatus.SUBMITTED;
            changed = true;
        }
        if (changed) {
            incrementStateVersion();
            updatedAt = now;
        }
    }

    public void markFailed(Instant now) {
        if (status == OrderStatus.FAILED && finalizationReason == OrderFinalizationReason.NO_EXTERNAL_CALL) {
            return;
        }
        if (status != OrderStatus.SUBMITTING) {
            return;
        }
        status = OrderStatus.FAILED;
        finalizedAt = now;
        finalizationReason = OrderFinalizationReason.NO_EXTERNAL_CALL;
        incrementStateVersion();
        updatedAt = now;
    }

    public void markRejected(String externalOrderId, Instant now) {
        if (status == OrderStatus.REJECTED
                && finalizationReason == OrderFinalizationReason.BROKER_REJECTED) {
            if (attachExternalOrderId(externalOrderId)) {
                incrementStateVersion();
                updatedAt = now;
            }
            return;
        }
        if (status != OrderStatus.SUBMITTING && status != OrderStatus.UNKNOWN) {
            return;
        }
        attachExternalOrderId(externalOrderId);
        status = OrderStatus.REJECTED;
        finalizedAt = now;
        finalizationReason = OrderFinalizationReason.BROKER_REJECTED;
        incrementStateVersion();
        updatedAt = now;
    }

    public void markUnknown(Instant now) {
        if (status != OrderStatus.SUBMITTING) {
            return;
        }
        status = OrderStatus.UNKNOWN;
        incrementStateVersion();
        updatedAt = now;
    }

    /** Applies one already-validated cumulative broker snapshot without finalizing the order. */
    public boolean applyReconciliation(OrderSnapshotInterpretation snapshot, Instant now) {
        if (snapshot == null || now == null) {
            throw new IllegalArgumentException("snapshot and now are required");
        }
        if (tradeDate != null && snapshot.brokerTradeDate() != null
                && !tradeDate.equals(snapshot.brokerTradeDate())) {
            throw new IllegalStateException("broker trade date must be validated before apply");
        }

        boolean visibleChange = false;
        if (status != snapshot.targetStatus()) {
            status = snapshot.targetStatus();
            visibleChange = true;
        }
        if (tradeDate == null && snapshot.brokerTradeDate() != null) {
            tradeDate = snapshot.brokerTradeDate();
            visibleChange = true;
        }
        if (!Objects.equals(filledQuantity, snapshot.filledQuantity())) {
            filledQuantity = snapshot.filledQuantity();
            visibleChange = true;
        }
        if (!Objects.equals(filledNotional, snapshot.filledNotional())) {
            filledNotional = snapshot.filledNotional();
            visibleChange = true;
        }
        BigDecimal effectiveAverage = snapshot.averageFillPrice() == null
                ? averageFillPrice
                : snapshot.averageFillPrice();
        if (!sameNumericValue(averageFillPrice, effectiveAverage)) {
            averageFillPrice = effectiveAverage;
            visibleChange = true;
        }
        if (!Objects.equals(brokerRemainingQuantity, snapshot.brokerRemainingQuantity())) {
            brokerRemainingQuantity = snapshot.brokerRemainingQuantity();
            visibleChange = true;
        }
        Long effectiveCanceled = snapshot.cancelConfirmedQuantity() == null
                ? brokerCanceledQuantity
                : snapshot.cancelConfirmedQuantity();
        if (!Objects.equals(brokerCanceledQuantity, effectiveCanceled)) {
            brokerCanceledQuantity = effectiveCanceled;
            visibleChange = true;
        }

        if (visibleChange) {
            incrementStateVersion();
        }
        lastReconciledAt = now;
        updatedAt = now;
        return visibleChange;
    }

    /** Establishes the notification baseline for legacy orders exactly once. */
    public boolean baselineNotifications(Instant now) {
        Objects.requireNonNull(now, "now");
        if (notificationBaselinedAt != null) {
            return false;
        }
        notificationBaselinedAt = now;
        updatedAt = now;
        return true;
    }

    /** Finalizes a stable terminal broker snapshot. Finalization metadata is operational-only. */
    public boolean finalizeStableBrokerSnapshot(Instant now) {
        Objects.requireNonNull(now, "now");
        if (finalizedAt != null) {
            return false;
        }
        if (status != OrderStatus.FILLED && status != OrderStatus.CANCELED) {
            throw new IllegalStateException("only FILLED or CANCELED orders can be finalized as stable");
        }
        finalizedAt = now;
        finalizationReason = OrderFinalizationReason.BROKER_SNAPSHOT_STABLE;
        updatedAt = now;
        // finalizedAt/finalizationReason are not exposed by the current Order API DTO.
        return true;
    }

    private static boolean sameNumericValue(BigDecimal left, BigDecimal right) {
        return left == null ? right == null : right != null && left.compareTo(right) == 0;
    }

    private boolean attachExternalOrderId(String externalOrderId) {
        if (externalOrderId == null || externalOrderId.isBlank()) {
            return false;
        }
        if (this.externalOrderId != null && !this.externalOrderId.equals(externalOrderId)) {
            throw new IllegalStateException("external order id cannot be overwritten");
        }
        if (this.externalOrderId == null) {
            this.externalOrderId = externalOrderId;
            return true;
        }
        return false;
    }

    private void incrementStateVersion() {
        stateVersion = stateVersion == null ? 1L : stateVersion + 1L;
    }

}
