package com.ssafy._dollars.domain.chat.ai.event;

import java.time.Instant;
import java.util.Objects;
import java.util.UUID;

import tools.jackson.databind.JsonNode;

public record AiChatEventEnvelope(
        UUID eventId,
        String eventType,
        int eventVersion,
        Instant occurredAt,
        String producer,
        Long chatId,
        Long aiJobId,
        UUID executionId,
        Long sequenceNo,
        JsonNode payload
) {

    public AiChatEventEnvelope {
        Objects.requireNonNull(eventId, "eventId");
        Objects.requireNonNull(eventType, "eventType");
        Objects.requireNonNull(occurredAt, "occurredAt");
        Objects.requireNonNull(producer, "producer");
        Objects.requireNonNull(chatId, "chatId");
        Objects.requireNonNull(aiJobId, "aiJobId");
        Objects.requireNonNull(executionId, "executionId");
        Objects.requireNonNull(sequenceNo, "sequenceNo");
        Objects.requireNonNull(payload, "payload");
    }
}
