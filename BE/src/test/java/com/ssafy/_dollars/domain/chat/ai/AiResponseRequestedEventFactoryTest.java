package com.ssafy._dollars.domain.chat.ai;

import com.fasterxml.jackson.databind.json.JsonMapper;
import com.ssafy._dollars.domain.chat.constant.AiEventProducers;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.constant.AiKafkaTopics;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.entity.OutboxEvent;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import tools.jackson.databind.ObjectMapper;

import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class AiResponseRequestedEventFactoryTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 4, 30);

    private final AiResponseRequestedEventFactory factory = new AiResponseRequestedEventFactory(
            new ObjectMapper(),
            JsonMapper.builder().findAndAddModules().build()
    );

    @Test
    void createsImmutableOutboxEnvelopeWithSharedEventIdAndUtcInstants() {
        UUID eventId = UUID.randomUUID();
        Message message = message(1000L, "현재 요청");
        AiJob job = AiJob.requested(100L, 1000L, eventId, NOW.plusMinutes(5), NOW);
        ReflectionTestUtils.setField(job, "aiJobId", 500L);

        OutboxEvent outbox = factory.create(
                eventId,
                job,
                42L,
                message,
                new AiContextSnapshot(null, List.of(), new AiContextMessage(1000L, "USER", "현재 요청")),
                NOW,
                NOW.plusMinutes(5)
        );

        assertThat(outbox.getEventId()).isEqualTo(eventId);
        assertThat(outbox.getTopic()).isEqualTo(AiKafkaTopics.REQUEST);
        assertThat(outbox.getEventType()).isEqualTo(AiEventTypes.AI_RESPONSE_REQUESTED);
        assertThat(outbox.getMessageKey()).isEqualTo("100");
        assertThat(outbox.getEventBody().get("eventId").asText()).isEqualTo(eventId.toString());
        assertThat(outbox.getEventBody().get("eventType").asText())
                .isEqualTo(AiEventTypes.AI_RESPONSE_REQUESTED);
        assertThat(outbox.getEventBody().get("producer").asText()).isEqualTo(AiEventProducers.BACKEND);
        assertThat(outbox.getEventBody().get("occurredAt").asText())
                .isEqualTo(NOW.toInstant(ZoneOffset.UTC).toString());
        assertThat(outbox.getEventBody().get("payload").get("deadlineAt").asText())
                .isEqualTo(NOW.plusMinutes(5).toInstant(ZoneOffset.UTC).toString());
    }

    @Test
    void rejectsSerializedEnvelopeOver256KiB() {
        String oversized = "x".repeat(270_000);
        Message message = message(1000L, oversized);
        UUID eventId = UUID.randomUUID();
        AiJob job = AiJob.requested(100L, 1000L, eventId, NOW.plusMinutes(5), NOW);
        ReflectionTestUtils.setField(job, "aiJobId", 500L);

        assertThatThrownBy(() -> factory.create(
                eventId,
                job,
                42L,
                message,
                new AiContextSnapshot(null, List.of(), new AiContextMessage(1000L, "USER", oversized)),
                NOW,
                NOW.plusMinutes(5)
        )).isInstanceOfSatisfying(BusinessException.class, exception ->
                assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.AI_CONTEXT_TOO_LARGE)
        );
    }

    private static Message message(Long id, String content) {
        Message message = Message.builder().chatId(100L).role(MessageRole.USER).content(content).build();
        ReflectionTestUtils.setField(message, "id", id);
        return message;
    }
}
