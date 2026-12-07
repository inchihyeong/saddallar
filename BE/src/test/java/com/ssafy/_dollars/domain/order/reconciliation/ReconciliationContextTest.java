package com.ssafy._dollars.domain.order.reconciliation;

import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.time.LocalDate;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ReconciliationContextTest {

    @Test
    void usesKoreaCalendarDateForUtcSubmittedAtWithoutPersistingItAsBrokerDate() {
        Order order = order(Instant.parse("2026-09-22T15:30:00Z"), null);
        OrderExecution execution = execution(Instant.parse("2026-09-22T15:20:00Z"));

        ReconciliationContext context = ReconciliationContext.from(order, execution);

        assertThat(context.queryTradeDate()).isEqualTo(LocalDate.of(2026, 9, 23));
        assertThat(context.brokerTradeDate()).isNull();
    }

    @Test
    void prefersBrokerTradeDateAndFallsBackToDispatchAuthorizationTime() {
        ReconciliationContext authoritative = ReconciliationContext.from(
                order(null, LocalDate.of(2026, 9, 20)), execution(Instant.parse("2026-09-22T15:30:00Z")));
        ReconciliationContext dispatchFallback = ReconciliationContext.from(order(null, null),
                execution(Instant.parse("2026-09-22T15:30:00Z")));

        assertThat(authoritative.queryTradeDate()).isEqualTo(LocalDate.of(2026, 9, 20));
        assertThat(dispatchFallback.queryTradeDate()).isEqualTo(LocalDate.of(2026, 9, 23));
        assertThat(dispatchFallback.brokerTradeDate()).isNull();
    }

    private static Order order(Instant submittedAt, LocalDate brokerDate) {
        Order order = mock(Order.class);
        when(order.getId()).thenReturn(41L);
        when(order.getOrderExecutionId()).thenReturn(51L);
        when(order.getAccountId()).thenReturn(7);
        when(order.getEnvironment()).thenReturn("real");
        when(order.getBrokerCode()).thenReturn("KIS");
        when(order.getTradeDate()).thenReturn(brokerDate);
        when(order.getSubmittedAt()).thenReturn(submittedAt);
        when(order.getExternalOrderId()).thenReturn("0000001234");
        when(order.getSymbol()).thenReturn("005930");
        when(order.getSide()).thenReturn(OrderSide.BUY);
        when(order.getOrderType()).thenReturn(OrderType.LIMIT);
        when(order.getRequestedQuantity()).thenReturn(10L);
        when(order.getRequestedPrice()).thenReturn(70_000L);
        when(order.getStatus()).thenReturn(OrderStatus.SUBMITTED);
        when(order.getFilledQuantity()).thenReturn(0L);
        when(order.getFilledNotional()).thenReturn(0L);
        return order;
    }

    private static OrderExecution execution(Instant dispatchAuthorizedAt) {
        OrderExecution execution = mock(OrderExecution.class);
        when(execution.getId()).thenReturn(51L);
        when(execution.getAccountId()).thenReturn(7);
        when(execution.getEnvironment()).thenReturn("real");
        when(execution.getBrokerCode()).thenReturn("KIS");
        when(execution.getDispatchAuthorizedAt()).thenReturn(dispatchAuthorizedAt);
        return execution;
    }
}
