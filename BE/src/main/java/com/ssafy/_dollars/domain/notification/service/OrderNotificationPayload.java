package com.ssafy._dollars.domain.notification.service;

import java.math.BigDecimal;
import java.util.UUID;

public record OrderNotificationPayload(
        UUID eventId,
        Long orderId,
        String approvalId,
        Long userId,
        Long stateVersion,
        String eventType,
        Short payloadVersion,
        String status,
        Long requestedQuantity,
        Long filledQuantity,
        Long brokerRemainingQuantity,
        Long brokerCanceledQuantity,
        Long filledNotional,
        BigDecimal averageFillPrice,
        String side,
        String orderType,
        Long chatId,
        Long messageId
) {
}
