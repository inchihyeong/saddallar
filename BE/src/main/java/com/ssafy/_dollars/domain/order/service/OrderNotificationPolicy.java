package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import org.springframework.stereotype.Component;

/** Pure policy for deciding which durable user notifications a state mutation needs. */
@Component
public class OrderNotificationPolicy {

    public Decision decide(
            OrderStatus previousStatus,
            long previousStateVersion,
            OrderStatus currentStatus,
            long currentStateVersion,
            OrderType orderType
    ) {
        if (currentStatus == null || currentStatus == OrderStatus.SUBMITTING
                || currentStateVersion <= previousStateVersion) {
            return Decision.none();
        }
        boolean chat = previousStatus != currentStatus && isChatState(currentStatus);
        return new Decision(true, chat, chat ? currentStatus : null);
    }

    private static boolean isChatState(OrderStatus status) {
        return status == OrderStatus.SUBMITTED
                || status == OrderStatus.FILLED
                || status == OrderStatus.CANCELED
                || status == OrderStatus.REJECTED
                || status == OrderStatus.FAILED
                || status == OrderStatus.UNKNOWN;
    }

    public record Decision(boolean outboxRequired, boolean chatRequired, OrderStatus chatStatus) {
        public static Decision none() {
            return new Decision(false, false, null);
        }

        public String businessKey(Long orderId) {
            return chatRequired ? "ORDER:%s:%s".formatted(orderId, chatStatus.name()) : null;
        }
    }
}
