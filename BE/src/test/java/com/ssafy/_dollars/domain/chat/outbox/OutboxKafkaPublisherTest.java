package com.ssafy._dollars.domain.chat.outbox;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.kafka.core.KafkaTemplate;

import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;

import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class OutboxKafkaPublisherTest {

    @Mock
    private KafkaTemplate<String, String> kafkaTemplate;

    @Test
    void publishesImmutableJsonStringWithTopicAndMessageKey() throws Exception {
        OutboxRelayProperties properties = properties();
        OutboxKafkaPublisher publisher = new OutboxKafkaPublisher(kafkaTemplate, properties);
        ClaimedOutboxEvent event = new ClaimedOutboxEvent(
                10L,
                UUID.randomUUID(),
                "ai.chat.request",
                "42",
                "AI_RESPONSE_REQUESTED",
                "{\"eventId\":\"immutable\"}",
                1,
                "pod-a"
        );
        when(kafkaTemplate.send(eq(event.topic()), eq(event.messageKey()), eq(event.eventBody())))
                .thenReturn(CompletableFuture.completedFuture(null));

        publisher.publish(event);

        verify(kafkaTemplate).send(event.topic(), event.messageKey(), event.eventBody());
    }

    private static OutboxRelayProperties properties() {
        return new OutboxRelayProperties(
                false,
                "pod-a",
                500,
                1,
                Duration.ofSeconds(30),
                Duration.ofSeconds(12),
                10,
                Duration.ofSeconds(1),
                Duration.ofSeconds(60)
        );
    }
}
