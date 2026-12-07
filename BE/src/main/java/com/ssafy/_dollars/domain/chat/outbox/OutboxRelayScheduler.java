package com.ssafy._dollars.domain.chat.outbox;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Slf4j
@Component
@RequiredArgsConstructor
@ConditionalOnProperty(
        prefix = "ai.outbox.relay",
        name = "enabled",
        havingValue = "true"
)
public class OutboxRelayScheduler {

    private final OutboxClaimService claimService;
    private final OutboxKafkaPublisher publisher;
    private final OutboxStateService stateService;

    @Scheduled(fixedDelayString = "${ai.outbox.relay.poll-delay-ms:500}")
    public void relay() {
        try {
            claimService.claim().forEach(this::publishOne);
        } catch (Exception exception) {
            log.atError()
                    .addKeyValue("event", "outbox_relay_iteration_failed")
                    .log("Outbox relay iteration failed", exception);
        }
    }

    private void publishOne(ClaimedOutboxEvent event) {
        try {
            publisher.publish(event);
            stateService.markPublished(
                    event.outboxId(),
                    event.lockedBy(),
                    event.attemptCount()
            );
        } catch (Exception exception) {
            log.atWarn()
                    .addKeyValue("event", "outbox_publish_failed")
                    .addKeyValue("outboxId", event.outboxId())
                    .addKeyValue("eventId", event.eventId())
                    .addKeyValue("eventType", event.eventType())
                    .addKeyValue("topic", event.topic())
                    .addKeyValue("attemptCount", event.attemptCount())
                    .addKeyValue("lockedBy", event.lockedBy())
                    .log("Outbox event publish failed", exception);
            stateService.handleFailure(
                    event.outboxId(),
                    event.lockedBy(),
                    event.attemptCount(),
                    exception
            );
        }
    }
}
