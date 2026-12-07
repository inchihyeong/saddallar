package com.ssafy._dollars.domain.chat.ai;

import java.time.Instant;
import java.util.Objects;
import java.util.UUID;

public record AiResponseRequestedEvent(
        UUID eventId,
        String eventType,
        int eventVersion,
        Instant occurredAt,
        String producer,
        Long chatId,
        Long aiJobId,
        Payload payload
) {
    public AiResponseRequestedEvent {
        Objects.requireNonNull(eventId, "eventId");
        Objects.requireNonNull(eventType, "eventType");
        Objects.requireNonNull(occurredAt, "occurredAt");
        Objects.requireNonNull(producer, "producer");
        Objects.requireNonNull(chatId, "chatId");
        Objects.requireNonNull(aiJobId, "aiJobId");
        Objects.requireNonNull(payload, "payload");
    }

    public record Payload(
            Long userId,
            Long userMessageId,
            Instant deadlineAt,
            AiContextSnapshot context
    ) {
        public Payload {
            Objects.requireNonNull(userId, "userId");
            Objects.requireNonNull(userMessageId, "userMessageId");
            Objects.requireNonNull(deadlineAt, "deadlineAt");
            Objects.requireNonNull(context, "context");
        }
    }
}
