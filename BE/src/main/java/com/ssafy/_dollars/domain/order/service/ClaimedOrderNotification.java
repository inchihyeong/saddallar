package com.ssafy._dollars.domain.order.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.ssafy._dollars.domain.order.entity.OrderNotificationOutbox;

import java.util.UUID;

public record ClaimedOrderNotification(
        Long outboxId,
        UUID eventId,
        Long orderId,
        Long userId,
        Long stateVersion,
        String eventType,
        Short payloadVersion,
        JsonNode payload,
        UUID claimToken,
        String lockedBy,
        int attemptCount
) {

    public static ClaimedOrderNotification from(OrderNotificationOutbox outbox) {
        return new ClaimedOrderNotification(
                outbox.getId(),
                outbox.getEventId(),
                outbox.getOrderId(),
                outbox.getUserId(),
                outbox.getStateVersion(),
                outbox.getEventType(),
                outbox.getPayloadVersion(),
                outbox.getPayload(),
                outbox.getClaimToken(),
                outbox.getLockedBy(),
                outbox.getAttemptCount()
        );
    }
}
