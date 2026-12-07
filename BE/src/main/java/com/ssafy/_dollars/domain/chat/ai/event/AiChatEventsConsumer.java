package com.ssafy._dollars.domain.chat.ai.event;

import com.ssafy._dollars.domain.chat.constant.AiKafkaTopics;
import com.ssafy._dollars.domain.chat.notification.AiChatNotification;
import com.ssafy._dollars.domain.chat.notification.AiChatNotificationPublisher;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.support.Acknowledgment;
import org.springframework.stereotype.Component;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Component
@RequiredArgsConstructor
@ConditionalOnProperty(
        prefix = "ai.kafka.chat-events-consumer",
        name = "enabled",
        havingValue = "true"
)
public class AiChatEventsConsumer {

    private final AiChatEventParser parser;
    private final AiChatEventProcessor processor;
    private final AiChatNotificationPublisher notificationPublisher;

    @KafkaListener(
            topics = AiKafkaTopics.EVENTS,
            containerFactory = "aiChatEventsKafkaListenerContainerFactory"
    )
    public void consume(
            ConsumerRecord<String, String> record,
            Acknowledgment acknowledgment
    ) {
        try {
            AiChatEventEnvelope event = parser.parse(record.key(), record.value());
            AiEventProcessingOutcome outcome = processor.processOutcome(event);
            logProcessingResult(record, event, outcome.result());
            publishNotificationBestEffort(outcome.notification());
            acknowledgment.acknowledge();
        } catch (AiEventPermanentException exception) {
            log.atWarn()
                    .addKeyValue("event", "ai_event_rejected")
                    .addKeyValue("topic", record.topic())
                    .addKeyValue("partition", record.partition())
                    .addKeyValue("offset", record.offset())
                    .addKeyValue("kafkaKey", record.key())
                    .addKeyValue("reason", exception.getMessage())
                    .log("AI event permanently rejected");
            acknowledgment.acknowledge();
        } catch (RuntimeException exception) {
            log.atError()
                    .addKeyValue("event", "ai_event_processing_failed")
                    .addKeyValue("topic", record.topic())
                    .addKeyValue("partition", record.partition())
                    .addKeyValue("offset", record.offset())
                    .addKeyValue("kafkaKey", record.key())
                    .log("AI event processing failed; record will be retried", exception);
            throw exception;
        }
    }

    private void publishNotificationBestEffort(AiChatNotification notification) {
        if (notification == null) {
            return;
        }
        try {
            notificationPublisher.publish(notification);
        } catch (RuntimeException exception) {
            log.atWarn()
                    .addKeyValue("event", "ai_notification_publish_failed")
                    .addKeyValue("eventId", notification.eventId())
                    .addKeyValue("eventType", notification.eventType())
                    .addKeyValue("userId", notification.userId())
                    .addKeyValue("chatId", notification.chatId())
                    .addKeyValue("aiJobId", notification.aiJobId())
                    .log("AI notification publish failed; Kafka event remains acknowledged", exception);
        }
    }

    private void logProcessingResult(
            ConsumerRecord<String, String> record,
            AiChatEventEnvelope event,
            AiEventProcessingResult result
    ) {
        String eventName = switch (result) {
            case APPLIED -> "ai_event_applied";
            case DUPLICATE -> "ai_event_duplicate";
            case LATE_RECORDED -> "ai_event_late_recorded";
        };

        log.atInfo()
                .addKeyValue("event", eventName)
                .addKeyValue("eventId", event.eventId())
                .addKeyValue("eventType", event.eventType())
                .addKeyValue("chatId", event.chatId())
                .addKeyValue("aiJobId", event.aiJobId())
                .addKeyValue("executionId", event.executionId())
                .addKeyValue("sequenceNo", event.sequenceNo())
                .addKeyValue("topic", record.topic())
                .addKeyValue("partition", record.partition())
                .addKeyValue("offset", record.offset())
                .log("AI chat event processing committed");
    }
}
