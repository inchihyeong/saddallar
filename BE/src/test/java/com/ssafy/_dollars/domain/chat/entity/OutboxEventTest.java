package com.ssafy._dollars.domain.chat.entity;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalStateException;

import java.time.LocalDateTime;
import java.util.UUID;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.ssafy._dollars.domain.chat.constant.AiEventProducers;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.constant.AiKafkaTopics;

import org.junit.jupiter.api.Test;

class OutboxEventTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 12, 0);

    @Test
    void movesThroughClaimRetryAndFailureStates() {
        OutboxEvent event = newEvent();

        event.claim("worker-1", NOW.plusMinutes(1));
        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.PUBLISHING);
        assertThat(event.getAttemptCount()).isEqualTo(1);

        event.releaseForRetry(NOW.plusMinutes(2), "KAFKA_TIMEOUT");
        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.PENDING);
        assertThat(event.getLockedBy()).isNull();

        event.claim("worker-2", NOW.plusMinutes(3));
        event.markFailed(NOW.plusMinutes(4), "KAFKA_UNAVAILABLE");
        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.FAILED);
        assertThat(event.getFailedAt()).isEqualTo(NOW.plusMinutes(4));
    }

    @Test
    void publishedStateCannotBeChangedAgain() {
        OutboxEvent event = newEvent();
        event.claim("worker-1", NOW.plusMinutes(1));
        event.markPublished(NOW.plusMinutes(2));

        assertThatIllegalStateException()
                .isThrownBy(() -> event.claim("worker-2", NOW.plusMinutes(3)));
        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.PUBLISHED);
    }

    @Test
    void reclaimsOnlyExpiredPublishingLease() {
        OutboxEvent event = newEvent();
        event.claim("worker-1", NOW.plusMinutes(1));

        event.reclaimExpired("worker-2", NOW.plusMinutes(2), NOW.plusMinutes(3));

        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.PUBLISHING);
        assertThat(event.getLockedBy()).isEqualTo("worker-2");
        assertThat(event.getLockedUntil()).isEqualTo(NOW.plusMinutes(3));
        assertThat(event.getAttemptCount()).isEqualTo(2);
    }

    @Test
    void rejectsReclaimBeforeLeaseExpiry() {
        OutboxEvent event = newEvent();
        event.claim("worker-1", NOW.plusMinutes(1));

        assertThatIllegalStateException()
                .isThrownBy(() -> event.reclaimExpired(
                        "worker-2",
                        NOW,
                        NOW.plusMinutes(2)
                ));
        assertThat(event.getLockedBy()).isEqualTo("worker-1");
    }

    private OutboxEvent newEvent() {
        return OutboxEvent.builder()
                .eventId(UUID.randomUUID())
                .aggregateType("AI_JOB")
                .aggregateId(10L)
                .topic(AiKafkaTopics.REQUEST)
                .messageKey("10")
                .eventType(AiEventTypes.AI_RESPONSE_REQUESTED)
                .eventVersion((short) 1)
                .eventBody(JsonNodeFactory.instance.objectNode()
                        .put("eventType", AiEventTypes.AI_RESPONSE_REQUESTED)
                        .put("producer", AiEventProducers.BACKEND)
                        .put("aiJobId", 10L))
                .availableAt(NOW)
                .build();
    }
}
