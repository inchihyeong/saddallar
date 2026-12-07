package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;
import org.junit.jupiter.api.Test;

import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThat;

class OrderSystemMessageFormatterTest {

    private static final Instant NOW = Instant.parse("2026-09-23T01:00:00Z");

    private final OrderSystemMessageFormatter formatter = new OrderSystemMessageFormatter();

    @Test
    void formatsMarketBuySubmittedAsAnAcceptedMarketOrder() {
        String message = formatter.format(submitted(OrderSide.BUY, OrderType.MARKET, null));

        assertThat(message)
                .contains("삼성전자", "2주", "시장가", "매수", "주문", "접수")
                .doesNotContain("체결됐", "매수했습니다");
    }

    @Test
    void formatsMarketSellSubmittedAsAnAcceptedMarketOrder() {
        String message = formatter.format(submitted(OrderSide.SELL, OrderType.MARKET, null));

        assertThat(message).contains("시장가", "매도", "주문", "접수");
    }

    @Test
    void formatsLimitBuySubmittedWithRequestedPrice() {
        String message = formatter.format(submitted(OrderSide.BUY, OrderType.LIMIT, 71_000L));

        assertThat(message).contains("지정가 71,000원", "매수", "주문", "접수");
    }

    @Test
    void formatsLimitSellSubmittedWithRequestedPrice() {
        String message = formatter.format(submitted(OrderSide.SELL, OrderType.LIMIT, 71_000L));

        assertThat(message).contains("지정가 71,000원", "매도", "주문", "접수");
    }

    private Order submitted(OrderSide side, OrderType type, Long requestedPrice) {
        Order order = Order.submitting(
                1L,
                2L,
                7L,
                3,
                "demo",
                "KIS",
                "005930",
                "삼성전자",
                side,
                type,
                2L,
                requestedPrice,
                NOW
        );
        order.markSubmitted("broker-order-1", NOW);
        return order;
    }
}
