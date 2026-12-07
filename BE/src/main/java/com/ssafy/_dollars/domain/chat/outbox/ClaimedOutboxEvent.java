package com.ssafy._dollars.domain.chat.outbox;

import com.ssafy._dollars.domain.chat.entity.OutboxEvent;

import java.util.Objects;
import java.util.UUID;

public record ClaimedOutboxEvent(
        Long outboxId,
        UUID eventId,
        String topic,
        String messageKey,
        String eventType,
        String eventBody,
        int attemptCount,
        String lockedBy
) {
    public ClaimedOutboxEvent {
        Objects.requireNonNull(outboxId, "outboxId");
        Objects.requireNonNull(eventId, "eventId");
        Objects.requireNonNull(topic, "topic");
        Objects.requireNonNull(messageKey, "messageKey");
        Objects.requireNonNull(eventType, "eventType");
        Objects.requireNonNull(eventBody, "eventBody");
        Objects.requireNonNull(lockedBy, "lockedBy");
        if (attemptCount <= 0) {
            throw new IllegalArgumentException("attemptCount must be positive");
        }
    }

    public static ClaimedOutboxEvent from(OutboxEvent event) {
        return new ClaimedOutboxEvent(
                event.getOutboxId(),
                event.getEventId(),
                event.getTopic(),
                event.getMessageKey(),
                event.getEventType(),
                event.getEventBody().toString(),
                event.getAttemptCount(),
                event.getLockedBy()
        );
    }
}
