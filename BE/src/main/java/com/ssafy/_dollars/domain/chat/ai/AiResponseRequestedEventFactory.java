package com.ssafy._dollars.domain.chat.ai;

import com.ssafy._dollars.domain.chat.constant.AiAggregateTypes;
import com.ssafy._dollars.domain.chat.constant.AiEventProducers;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.constant.AiKafkaTopics;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.OutboxEvent;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.UUID;

@Component
@RequiredArgsConstructor
public class AiResponseRequestedEventFactory {

    static final int MAX_AI_REQUEST_EVENT_BYTES = 256 * 1024;
    private static final short EVENT_VERSION = 1;

    private final ObjectMapper objectMapper;
    private final com.fasterxml.jackson.databind.ObjectMapper hibernateJsonMapper;

    public OutboxEvent create(
            UUID requestEventId,
            AiJob aiJob,
            Long userId,
            Message userMessage,
            AiContextSnapshot context,
            LocalDateTime now,
            LocalDateTime deadlineAt
    ) {
        AiResponseRequestedEvent event = new AiResponseRequestedEvent(
                requestEventId,
                AiEventTypes.AI_RESPONSE_REQUESTED,
                EVENT_VERSION,
                now.toInstant(ZoneOffset.UTC),
                AiEventProducers.BACKEND,
                aiJob.getChatId(),
                aiJob.getAiJobId(),
                new AiResponseRequestedEvent.Payload(
                        userId,
                        userMessage.getId(),
                        deadlineAt.toInstant(ZoneOffset.UTC),
                        context
                )
        );

        JsonNode serializedEvent = objectMapper.valueToTree(event);
        byte[] serializedBytes = objectMapper.writeValueAsBytes(serializedEvent);
        ensureWithinLimit(serializedBytes);

        com.fasterxml.jackson.databind.JsonNode eventBody;
        try {
            eventBody = hibernateJsonMapper.readTree(serializedBytes);
        } catch (IOException exception) {
            throw new BusinessException(ErrorCode.INTERNAL_ERROR);
        }

        return OutboxEvent.builder()
                .eventId(requestEventId)
                .aggregateType(AiAggregateTypes.AI_JOB)
                .aggregateId(aiJob.getAiJobId())
                .topic(AiKafkaTopics.REQUEST)
                .messageKey(String.valueOf(aiJob.getChatId()))
                .eventType(AiEventTypes.AI_RESPONSE_REQUESTED)
                .eventVersion(EVENT_VERSION)
                .eventBody(eventBody)
                .availableAt(now)
                .build();
    }

    private void ensureWithinLimit(byte[] serializedBytes) {
        if (serializedBytes.length > MAX_AI_REQUEST_EVENT_BYTES) {
            throw new BusinessException(ErrorCode.AI_CONTEXT_TOO_LARGE);
        }
    }
}
