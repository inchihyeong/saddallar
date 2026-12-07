package com.ssafy._dollars.domain.chat.outbox;

import com.ssafy._dollars.domain.chat.entity.OutboxEvent;
import com.ssafy._dollars.domain.chat.entity.OutboxEventStatus;
import com.ssafy._dollars.domain.chat.repository.OutboxEventRepository;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Clock;
import java.time.LocalDateTime;
import java.util.List;

@Slf4j
@Service
@RequiredArgsConstructor
public class OutboxClaimService {

    private final OutboxEventRepository outboxEventRepository;
    private final OutboxRelayProperties properties;
    private final Clock clock;

    @Transactional
    public List<ClaimedOutboxEvent> claim() {
        LocalDateTime now = LocalDateTime.now(clock);
        LocalDateTime lockedUntil = now.plus(properties.leaseDuration());
        List<OutboxEvent> events = outboxEventRepository.findClaimableForUpdate(
                now,
                properties.batchSize()
        );

        return events.stream()
                .map(event -> claimOne(event, now, lockedUntil))
                .toList();
    }

    private ClaimedOutboxEvent claimOne(
            OutboxEvent event,
            LocalDateTime now,
            LocalDateTime lockedUntil
    ) {
        if (event.getStatus() == OutboxEventStatus.PENDING) {
            event.claim(properties.instanceId(), lockedUntil);
            log.atDebug()
                    .addKeyValue("event", "outbox_claimed")
                    .addKeyValue("outboxId", event.getOutboxId())
                    .addKeyValue("eventId", event.getEventId())
                    .addKeyValue("eventType", event.getEventType())
                    .addKeyValue("topic", event.getTopic())
                    .addKeyValue("attemptCount", event.getAttemptCount())
                    .addKeyValue("lockedBy", properties.instanceId())
                    .log("Outbox event claimed");
        } else {
            event.reclaimExpired(properties.instanceId(), now, lockedUntil);
            log.atDebug()
                    .addKeyValue("event", "outbox_reclaimed")
                    .addKeyValue("outboxId", event.getOutboxId())
                    .addKeyValue("eventId", event.getEventId())
                    .addKeyValue("eventType", event.getEventType())
                    .addKeyValue("topic", event.getTopic())
                    .addKeyValue("attemptCount", event.getAttemptCount())
                    .addKeyValue("lockedBy", properties.instanceId())
                    .log("Expired outbox lease reclaimed");
        }
        return ClaimedOutboxEvent.from(event);
    }
}
