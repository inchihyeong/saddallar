package com.ssafy._dollars.domain.chat.ai.event;

import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.util.UUID;

import com.ssafy._dollars.domain.chat.notification.AiChatNotificationPublisher;
import com.ssafy._dollars.domain.chat.notification.AiChatNotification;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.InOrder;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.kafka.support.Acknowledgment;

@ExtendWith(MockitoExtension.class)
class AiChatEventsConsumerTest {

    @Mock
    private AiChatEventParser parser;

    @Mock
    private AiChatEventProcessor processor;

    @Mock
    private AiChatNotificationPublisher notificationPublisher;

    @Mock
    private Acknowledgment acknowledgment;

    private AiChatEventsConsumer consumer;

    @BeforeEach
    void setUp() {
        consumer = new AiChatEventsConsumer(parser, processor, notificationPublisher);
    }

    @Test
    void acknowledgesSuccessfulProcessing() {
        ConsumerRecord<String, String> record = record();
        AiChatEventEnvelope event = event();
        AiChatNotification notification = notification();
        when(parser.parse("100", "{}")) .thenReturn(event);
        when(processor.processOutcome(event)).thenReturn(
                new AiEventProcessingOutcome(AiEventProcessingResult.APPLIED, notification)
        );

        consumer.consume(record, acknowledgment);

        InOrder order = inOrder(processor, notificationPublisher, acknowledgment);
        order.verify(processor).processOutcome(event);
        order.verify(notificationPublisher).publish(notification);
        order.verify(acknowledgment).acknowledge();
    }

    @Test
    void acknowledgesPermanentContractFailure() {
        ConsumerRecord<String, String> record = record();
        when(parser.parse("100", "{}"))
                .thenThrow(new AiEventContractException("invalid event"));

        consumer.consume(record, acknowledgment);

        verify(acknowledgment).acknowledge();
        verify(processor, never()).processOutcome(any());
    }

    @Test
    void doesNotAcknowledgeTransientDatabaseFailure() {
        ConsumerRecord<String, String> record = record();
        AiChatEventEnvelope event = event();
        when(parser.parse("100", "{}")) .thenReturn(event);
        when(processor.processOutcome(event))
                .thenThrow(new DataAccessResourceFailureException("database unavailable"));

        assertThatThrownBy(() -> consumer.consume(record, acknowledgment))
                .isInstanceOf(DataAccessResourceFailureException.class);

        verify(acknowledgment, never()).acknowledge();
    }

    @Test
    void redisPublishFailureStillAcknowledgesKafkaRecord() {
        ConsumerRecord<String, String> record = record();
        AiChatEventEnvelope event = event();
        AiChatNotification notification = notification();
        when(parser.parse("100", "{}")).thenReturn(event);
        when(processor.processOutcome(event)).thenReturn(
                new AiEventProcessingOutcome(AiEventProcessingResult.APPLIED, notification)
        );
        doThrow(new RedisConnectionFailureException("redis unavailable"))
                .when(notificationPublisher).publish(notification);

        consumer.consume(record, acknowledgment);

        verify(acknowledgment).acknowledge();
    }

    @Test
    void duplicateAndLateResultsDoNotPublishNotifications() {
        ConsumerRecord<String, String> record = record();
        AiChatEventEnvelope event = event();
        when(parser.parse("100", "{}")).thenReturn(event);

        when(processor.processOutcome(event)).thenReturn(
                new AiEventProcessingOutcome(AiEventProcessingResult.DUPLICATE, null),
                new AiEventProcessingOutcome(AiEventProcessingResult.LATE_RECORDED, null)
        );

        consumer.consume(record, acknowledgment);
        consumer.consume(record, acknowledgment);

        verify(notificationPublisher, never()).publish(any());
        org.mockito.Mockito.verify(acknowledgment, org.mockito.Mockito.times(2)).acknowledge();
    }

    private static ConsumerRecord<String, String> record() {
        return new ConsumerRecord<>("ai.chat.events", 0, 10L, "100", "{}");
    }

    private static AiChatEventEnvelope event() {
        return new AiChatEventEnvelope(
                UUID.randomUUID(),
                "AI_JOB_STARTED",
                1,
                java.time.Instant.parse("2026-09-18T07:00:00Z"),
                "ai-agent",
                100L,
                500L,
                UUID.randomUUID(),
                1L,
                new tools.jackson.databind.ObjectMapper().createObjectNode()
        );
    }

    private static AiChatNotification notification() {
        return new AiChatNotification(
                UUID.fromString("11111111-1111-1111-1111-111111111111"),
                "AI_JOB_STARTED",
                1L,
                100L,
                500L,
                UUID.fromString("22222222-2222-2222-2222-222222222222"),
                1L,
                "PROCESSING",
                null,
                null,
                null,
                null,
                "처리 시작",
                java.time.Instant.parse("2026-09-18T07:00:00Z")
        );
    }
}
