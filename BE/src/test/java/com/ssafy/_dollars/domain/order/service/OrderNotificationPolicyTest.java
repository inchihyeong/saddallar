package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class OrderNotificationPolicyTest {

    private final OrderNotificationPolicy policy = new OrderNotificationPolicy();

    @Test
    void appliesTheFrozenNotificationMatrix() {
        assertDecision(OrderStatus.SUBMITTING, OrderStatus.SUBMITTING, OrderType.LIMIT, false, false);
        assertDecision(OrderStatus.SUBMITTING, OrderStatus.SUBMITTED, OrderType.LIMIT, true, true);
        assertDecision(OrderStatus.SUBMITTING, OrderStatus.SUBMITTED, OrderType.MARKET, true, true);
        assertDecision(OrderStatus.SUBMITTED, OrderStatus.PARTIALLY_FILLED, OrderType.LIMIT, true, false);
        assertDecision(OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED, OrderType.LIMIT, true, true);
        assertDecision(OrderStatus.PARTIALLY_FILLED, OrderStatus.CANCELED, OrderType.LIMIT, true, true);
        assertDecision(OrderStatus.SUBMITTING, OrderStatus.REJECTED, OrderType.LIMIT, true, true);
        assertDecision(OrderStatus.SUBMITTING, OrderStatus.FAILED, OrderType.LIMIT, true, true);
        assertDecision(OrderStatus.SUBMITTING, OrderStatus.UNKNOWN, OrderType.LIMIT, true, true);
    }

    @Test
    void emitsOutboxForSameStatusProgressionButNotForMetadataOnly() {
        assertDecision(OrderStatus.PARTIALLY_FILLED, OrderStatus.PARTIALLY_FILLED,
                OrderType.LIMIT, 3, 4, true, false);
        assertDecision(OrderStatus.FILLED, OrderStatus.FILLED,
                OrderType.LIMIT, 4, 4, false, false);
    }

    private void assertDecision(
            OrderStatus previous,
            OrderStatus current,
            OrderType type,
            boolean outbox,
            boolean chat
    ) {
        assertDecision(previous, current, type, 0, 1, outbox, chat);
    }

    private void assertDecision(
            OrderStatus previous,
            OrderStatus current,
            OrderType type,
            long previousVersion,
            long currentVersion,
            boolean outbox,
            boolean chat
    ) {
        OrderNotificationPolicy.Decision decision = policy.decide(
                previous, previousVersion, current, currentVersion, type);
        assertThat(decision.outboxRequired()).isEqualTo(outbox);
        assertThat(decision.chatRequired()).isEqualTo(chat);
        if (chat) {
            assertThat(decision.businessKey(42L)).isEqualTo("ORDER:42:" + current.name());
        }
    }
}
