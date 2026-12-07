package com.ssafy._dollars.domain.chat.outbox;

import lombok.RequiredArgsConstructor;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.stereotype.Component;

import java.util.concurrent.TimeUnit;

@Component
@RequiredArgsConstructor
public class OutboxKafkaPublisher {

    private final KafkaTemplate<String, String> kafkaTemplate;
    private final OutboxRelayProperties properties;

    public void publish(ClaimedOutboxEvent event)
            throws Exception {
        kafkaTemplate.send(
                        event.topic(),
                        event.messageKey(),
                        event.eventBody()
                )
                .get(properties.publishTimeout().toMillis(), TimeUnit.MILLISECONDS);
    }
}
