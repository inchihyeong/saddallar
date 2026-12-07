package com.ssafy._dollars.domain.order.dto.response;

import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;

import java.math.BigDecimal;
import java.time.Instant;

public record OrderSnapshotResponse(
        Long orderId,
        String approvalId,
        Long chatId,
        OrderStatus status,
        Long stateVersion,
        OrderSide side,
        OrderType orderType,
        Long requestedQuantity,
        Long filledQuantity,
        Long brokerRemainingQuantity,
        Long brokerCanceledQuantity,
        Long filledNotional,
        BigDecimal averageFillPrice,
        Instant submittedAt,
        Instant lastReconciledAt,
        Instant finalizedAt
) {

    /** Compatibility constructor for clients/tests that predate chat recovery metadata. */
    public OrderSnapshotResponse(
            Long orderId,
            String approvalId,
            OrderStatus status,
            Long stateVersion,
            OrderSide side,
            OrderType orderType,
            Long requestedQuantity,
            Long filledQuantity,
            Long brokerRemainingQuantity,
            Long brokerCanceledQuantity,
            Long filledNotional,
            BigDecimal averageFillPrice,
            Instant submittedAt,
            Instant lastReconciledAt,
            Instant finalizedAt
    ) {
        this(orderId, approvalId, null, status, stateVersion, side, orderType,
                requestedQuantity, filledQuantity, brokerRemainingQuantity,
                brokerCanceledQuantity, filledNotional, averageFillPrice,
                submittedAt, lastReconciledAt, finalizedAt);
    }

    public static OrderSnapshotResponse from(OrderApproval approval, Order order, Long chatId) {
        return new OrderSnapshotResponse(
                order.getId(),
                approval.getApprovalId(),
                chatId,
                order.getStatus(),
                order.getStateVersion(),
                order.getSide(),
                order.getOrderType(),
                order.getRequestedQuantity(),
                order.getFilledQuantity(),
                order.getBrokerRemainingQuantity(),
                order.getBrokerCanceledQuantity(),
                order.getFilledNotional(),
                order.getAverageFillPrice(),
                order.getSubmittedAt(),
                order.getLastReconciledAt(),
                order.getFinalizedAt()
        );
    }
}
