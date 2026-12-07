package com.ssafy._dollars.domain.chat.outbox;

import com.ssafy._dollars.domain.chat.entity.OutboxEvent;
import com.ssafy._dollars.domain.chat.entity.OutboxEventStatus;
import com.ssafy._dollars.domain.chat.repository.OutboxEventRepository;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Clock;
import java.time.Duration;
import java.time.LocalDateTime;

@Slf4j
@Service
@RequiredArgsConstructor
public class OutboxStateService {

    private final OutboxEventRepository outboxEventRepository;
    private final OutboxRelayProperties properties;
    private final Clock clock;

    @Transactional
    public void markPublished(Long outboxId, String owner, int attemptCount) {
        outboxEventRepository.findByIdForUpdate(outboxId).ifPresentOrElse(event -> {
            if (!isCurrentClaim(event, owner, attemptCount)) {
                logStaleResult(event, owner, attemptCount);
                return;
            }
            event.markPublished(LocalDateTime.now(clock));
            log.atInfo()
                    .addKeyValue("event", "outbox_publish_completed")
                    .addKeyValue("outboxId", event.getOutboxId())
                    .addKeyValue("eventId", event.getEventId())
                    .addKeyValue("eventType", event.getEventType())
                    .addKeyValue("topic", event.getTopic())
                    .addKeyValue("attemptCount", event.getAttemptCount())
                    .addKeyValue("lockedBy", owner)
                    .log("Outbox event published");
        }, () -> log.atWarn()
                .addKeyValue("event", "outbox_stale_result_ignored")
                .addKeyValue("outboxId", outboxId)
                .addKeyValue("claimedOwner", owner)
                .addKeyValue("claimedAttempt", attemptCount)
                .log("Outbox publish result ignored because event is missing"));
    }

    @Transactional
    public void handleFailure(
            Long outboxId,
            String owner,
            int attemptCount,
            Throwable failure
    ) {
        outboxEventRepository.findByIdForUpdate(outboxId).ifPresentOrElse(event -> {
            if (!isCurrentClaim(event, owner, attemptCount)) {
                logStaleResult(event, owner, attemptCount);
                return;
            }

            LocalDateTime now = LocalDateTime.now(clock);
            if (event.getAttemptCount() >= properties.maxAttempts()) {
                event.markFailed(now, OutboxErrorCodes.KAFKA_PUBLISH_FAILED);
                log.atError()
                        .addKeyValue("event", "outbox_publish_terminal_failed")
                        .addKeyValue("outboxId", event.getOutboxId())
                        .addKeyValue("eventId", event.getEventId())
                        .addKeyValue("eventType", event.getEventType())
                        .addKeyValue("topic", event.getTopic())
                        .addKeyValue("attemptCount", event.getAttemptCount())
                        .addKeyValue("lockedBy", owner)
                        .log("Outbox event reached the maximum publish attempts", failure);
                return;
            }

            Duration backoff = calculateBackoff(event.getAttemptCount());
            event.releaseForRetry(now.plus(backoff), OutboxErrorCodes.KAFKA_PUBLISH_FAILED);
            log.atWarn()
                    .addKeyValue("event", "outbox_publish_retry_scheduled")
                    .addKeyValue("outboxId", event.getOutboxId())
                    .addKeyValue("eventId", event.getEventId())
                    .addKeyValue("eventType", event.getEventType())
                    .addKeyValue("topic", event.getTopic())
                    .addKeyValue("attemptCount", event.getAttemptCount())
                    .addKeyValue("lockedBy", owner)
                    .addKeyValue("backoff", backoff)
                    .log("Outbox event publish retry scheduled", failure);
        }, () -> log.atWarn()
                .addKeyValue("event", "outbox_stale_result_ignored")
                .addKeyValue("outboxId", outboxId)
                .addKeyValue("claimedOwner", owner)
                .addKeyValue("claimedAttempt", attemptCount)
                .log("Outbox publish failure ignored because event is missing"));
    }

    Duration calculateBackoff(int attemptCount) {
        int exponent = Math.min(Math.max(attemptCount - 1, 0), 20);
        long multiplier = 1L << exponent;
        Duration calculated;
        try {
            calculated = properties.baseBackoff().multipliedBy(multiplier);
        } catch (ArithmeticException exception) {
            calculated = properties.maxBackoff();
        }
        return calculated.compareTo(properties.maxBackoff()) > 0
                ? properties.maxBackoff()
                : calculated;
    }

    private boolean isCurrentClaim(
            OutboxEvent event,
            String owner,
            int attemptCount
    ) {
        return event.getStatus() == OutboxEventStatus.PUBLISHING
                && owner != null
                && owner.equals(event.getLockedBy())
                && event.getAttemptCount() == attemptCount;
    }

    private void logStaleResult(
            OutboxEvent event,
            String owner,
            int attemptCount
    ) {
        log.atWarn()
                .addKeyValue("event", "outbox_stale_result_ignored")
                .addKeyValue("outboxId", event.getOutboxId())
                .addKeyValue("eventId", event.getEventId())
                .addKeyValue("eventType", event.getEventType())
                .addKeyValue("topic", event.getTopic())
                .addKeyValue("status", event.getStatus())
                .addKeyValue("claimedOwner", owner)
                .addKeyValue("currentOwner", event.getLockedBy())
                .addKeyValue("claimedAttempt", attemptCount)
                .addKeyValue("currentAttempt", event.getAttemptCount())
                .log("Stale outbox publish result ignored");
    }
}
