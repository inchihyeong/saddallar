package com.ssafy._dollars.domain.order.dto.response;

import com.ssafy._dollars.domain.order.entity.ApprovalStatus;
import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDateTime;
import java.util.List;

public record OrderApprovalResponse(
        String approvalId,
        String env,
        String symbol,
        String name,
        OrderSide side,
        Integer qty,
        OrderType orderType,
        Long price,
        Long estimatedAmount,
        boolean isEstimate,
        Long referencePrice,
        Long worstCaseAmount,
        boolean isFullSell,
        Long profitLoss,
        BigDecimal profitLossRate,
        List<String> warnings,
        LocalDateTime expiresAt,
        ApprovalStatus status,
        String orderId,
        Integer filledQty,
        Long filledPrice,
        String failureCode
) {

    public static OrderApprovalResponse of(OrderApproval approval, LocalDateTime now) {
        return of(approval, now, null, null);
    }

    public static OrderApprovalResponse of(OrderApproval approval, LocalDateTime now, OrderExecution execution) {
        return of(approval, now, execution, null);
    }

    /**
     * 승인안에 주문 실행 결과와 대사 결과를 얹어 카드가 보여 줄 상태를 만든다.
     *
     * <p>체결 수량·평균가·최종 상태는 대사가 orders 에 적어 둔 값을 쓴다. 대사가 만든 주문 행이
     * 아직 없으면(=주문을 보내는 중이거나 보내기 전에 실패했으면) 실행 기록만으로 상태를 정한다.</p>
     */
    public static OrderApprovalResponse of(
            OrderApproval approval, LocalDateTime now, OrderExecution execution, Order order) {
        return new OrderApprovalResponse(
                approval.getApprovalId(),
                approval.getEnvironment().toApiValue(),
                approval.getSymbol(),
                approval.getStockName(),
                approval.getSide(),
                approval.getQuantity(),
                approval.getOrderType(),
                approval.getPrice(),
                approval.getEstimatedAmount(),
                approval.isEstimate(),
                approval.getReferencePrice(),
                approval.getWorstCaseAmount(),
                approval.isFullSell(),
                approval.getProfitLoss(),
                approval.getProfitLossRate(),
                approval.getWarnings(),
                approval.getExpiresAt(),
                cardStatus(approval.displayStatus(now), execution, order),
                orderIdOf(approval, execution, order),
                filledQty(order),
                filledPrice(order),
                execution == null ? null : execution.getFailureCode()
        );
    }

    private static String orderIdOf(OrderApproval approval, OrderExecution execution, Order order) {
        if (order != null && order.getExternalOrderId() != null) {
            return order.getExternalOrderId();
        }
        if (execution != null && execution.getExternalOrderId() != null) {
            return execution.getExternalOrderId();
        }
        return approval.getBrokerOrderId();
    }

    private static Integer filledQty(Order order) {
        if (order == null || order.getFilledQuantity() == null) {
            return null;
        }
        return Math.toIntExact(order.getFilledQuantity());
    }

    private static Long filledPrice(Order order) {
        if (order == null || order.getAverageFillPrice() == null) {
            return null;
        }
        return order.getAverageFillPrice().setScale(0, RoundingMode.HALF_UP).longValue();
    }

    private static ApprovalStatus cardStatus(
            ApprovalStatus approvalStatus, OrderExecution execution, Order order) {
        if (approvalStatus != ApprovalStatus.APPROVED) {
            return approvalStatus;
        }
        if (order != null) {
            return switch (order.getStatus()) {
                case SUBMITTING, SUBMITTED -> ApprovalStatus.SUBMITTED;
                case PARTIALLY_FILLED -> ApprovalStatus.PARTIALLY_FILLED;
                case FILLED -> ApprovalStatus.FILLED;
                case CANCELED -> ApprovalStatus.CANCELED;
                case REJECTED, FAILED -> ApprovalStatus.REJECTED;
                case UNKNOWN -> ApprovalStatus.UNKNOWN;
            };
        }
        if (execution == null) {
            return approvalStatus;
        }
        return switch (execution.getStatus()) {
            case REQUESTED, EXECUTING, SUBMITTED -> ApprovalStatus.SUBMITTED;
            case PRECONDITION_FAILED, BROKER_REJECTED, REJECTED -> ApprovalStatus.REJECTED;
            case UNKNOWN -> ApprovalStatus.UNKNOWN;
        };
    }
}
