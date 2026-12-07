package com.ssafy._dollars.domain.order.reconciliation;

import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.Objects;

/** Immutable, credential-free identity and state snapshot used for one broker inquiry. */
public record ReconciliationContext(
        Long orderId,
        Integer accountId,
        String environment,
        String brokerCode,
        LocalDate queryTradeDate,
        LocalDate brokerTradeDate,
        String externalOrderId,
        String symbol,
        OrderSide side,
        OrderType orderType,
        Long requestedQuantity,
        Long requestedPrice,
        OrderStatus currentStatus,
        Long currentFilledQuantity,
        Long currentFilledNotional,
        BigDecimal currentAverageFillPrice,
        Long currentBrokerCanceledQuantity
) {
    public static final ZoneId KOREA_ZONE = ZoneId.of("Asia/Seoul");

    public ReconciliationContext {
        Objects.requireNonNull(orderId, "orderId");
        Objects.requireNonNull(accountId, "accountId");
        Objects.requireNonNull(environment, "environment");
        Objects.requireNonNull(brokerCode, "brokerCode");
        Objects.requireNonNull(symbol, "symbol");
        Objects.requireNonNull(side, "side");
        Objects.requireNonNull(orderType, "orderType");
        Objects.requireNonNull(requestedQuantity, "requestedQuantity");
        Objects.requireNonNull(currentStatus, "currentStatus");
        Objects.requireNonNull(currentFilledQuantity, "currentFilledQuantity");
        Objects.requireNonNull(currentFilledNotional, "currentFilledNotional");
    }

    /**
     * The query date is only a lookup bound. It does not become the Order's broker-confirmed trade date.
     */
    public static ReconciliationContext from(Order order, OrderExecution execution) {
        Objects.requireNonNull(order, "order");
        Objects.requireNonNull(execution, "execution");
        if (order.getId() == null || execution.getId() == null
                || !Objects.equals(order.getOrderExecutionId(), execution.getId())
                || !Objects.equals(order.getAccountId(), execution.getAccountId())
                || !Objects.equals(order.getUserId(), execution.getUserId())
                || !Objects.equals(order.getEnvironment(), execution.getEnvironment())
                || !Objects.equals(order.getBrokerCode(), execution.getBrokerCode())
                || (order.getExternalOrderId() != null && execution.getExternalOrderId() != null
                && !Objects.equals(order.getExternalOrderId(), execution.getExternalOrderId()))) {
            throw new IllegalArgumentException("order and execution identity do not match");
        }

        LocalDate queryDate = order.getTradeDate();
        if (queryDate == null && order.getSubmittedAt() != null) {
            queryDate = koreaDate(order.getSubmittedAt());
        }
        if (queryDate == null && execution.getDispatchAuthorizedAt() != null) {
            queryDate = koreaDate(execution.getDispatchAuthorizedAt());
        }

        return new ReconciliationContext(
                order.getId(), order.getAccountId(), order.getEnvironment(), order.getBrokerCode(),
                queryDate, order.getTradeDate(), order.getExternalOrderId(), order.getSymbol(),
                order.getSide(), order.getOrderType(), order.getRequestedQuantity(), order.getRequestedPrice(),
                order.getStatus(), order.getFilledQuantity(), order.getFilledNotional(), order.getAverageFillPrice(),
                order.getBrokerCanceledQuantity()
        );
    }

    public static LocalDate koreaDate(Instant instant) {
        return instant.atZone(KOREA_ZONE).toLocalDate();
    }
}
