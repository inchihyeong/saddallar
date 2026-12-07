package com.ssafy._dollars.domain.chat.outbox;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.constant.AiKafkaTopics;
import com.ssafy._dollars.domain.chat.entity.OutboxEvent;
import com.ssafy._dollars.domain.chat.entity.OutboxEventStatus;
import com.ssafy._dollars.domain.chat.repository.OutboxEventRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.Optional;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.BDDMockito.given;

@ExtendWith(MockitoExtension.class)
class OutboxStateServiceTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 4, 0);

    @Mock
    private OutboxEventRepository outboxEventRepository;

    private OutboxStateService stateService;

    @BeforeEach
    void setUp() {
        stateService = new OutboxStateService(
                outboxEventRepository,
                new OutboxRelayProperties(
                        false,
                        "pod-a",
                        500,
                        1,
                        Duration.ofSeconds(30),
                        Duration.ofSeconds(12),
                        2,
                        Duration.ofSeconds(1),
                        Duration.ofSeconds(60)
                ),
                Clock.fixed(NOW.toInstant(ZoneOffset.UTC), ZoneOffset.UTC)
        );
    }

    @Test
    void marksPublishedOnlyWhenCurrentOwnerStillHoldsLease() {
        OutboxEvent event = claimed("pod-a", 1);
        given(outboxEventRepository.findByIdForUpdate(10L)).willReturn(Optional.of(event));

        stateService.markPublished(10L, "pod-a", 1);

        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.PUBLISHED);
        assertThat(event.getPublishedAt()).isEqualTo(NOW);
        assertThat(event.getLockedBy()).isNull();
    }

    @Test
    void ignoresStalePublisherResultAfterReclaim() {
        OutboxEvent event = claimed("pod-b", 2);
        given(outboxEventRepository.findByIdForUpdate(10L)).willReturn(Optional.of(event));

        stateService.markPublished(10L, "pod-a", 1);

        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.PUBLISHING);
        assertThat(event.getLockedBy()).isEqualTo("pod-b");
    }

    @Test
    void ignoresStaleFailureAfterReclaim() {
        OutboxEvent event = claimed("pod-b", 2);
        given(outboxEventRepository.findByIdForUpdate(10L)).willReturn(Optional.of(event));

        stateService.handleFailure(10L, "pod-a", 1, new RuntimeException("stale failure"));

        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.PUBLISHING);
        assertThat(event.getLockedBy()).isEqualTo("pod-b");
        assertThat(event.getAttemptCount()).isEqualTo(2);
    }

    @Test
    void ignoresStaleSuccessFromOlderAttemptOfSameOwner() {
        OutboxEvent event = claimed("pod-a", 2);
        given(outboxEventRepository.findByIdForUpdate(10L)).willReturn(Optional.of(event));

        stateService.markPublished(10L, "pod-a", 1);

        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.PUBLISHING);
        assertThat(event.getAttemptCount()).isEqualTo(2);
        assertThat(event.getPublishedAt()).isNull();
    }

    @Test
    void ignoresStaleFailureFromOlderAttemptOfSameOwner() {
        OutboxEvent event = claimed("pod-a", 2);
        LocalDateTime availableAtBefore = event.getAvailableAt();
        given(outboxEventRepository.findByIdForUpdate(10L)).willReturn(Optional.of(event));

        stateService.handleFailure(10L, "pod-a", 1, new RuntimeException("stale failure"));

        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.PUBLISHING);
        assertThat(event.getAttemptCount()).isEqualTo(2);
        assertThat(event.getAvailableAt()).isEqualTo(availableAtBefore);
        assertThat(event.getFailedAt()).isNull();
    }

    @Test
    void schedulesExponentialRetryBeforeMaximumAttempts() {
        OutboxEvent event = claimed("pod-a", 1);
        given(outboxEventRepository.findByIdForUpdate(10L)).willReturn(Optional.of(event));

        stateService.handleFailure(10L, "pod-a", 1, new RuntimeException("broker down"));

        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.PENDING);
        assertThat(event.getAvailableAt()).isEqualTo(NOW.plusSeconds(1));
        assertThat(event.getLastErrorCode()).isEqualTo(OutboxErrorCodes.KAFKA_PUBLISH_FAILED);
        assertThat(event.getLockedBy()).isNull();
    }

    @Test
    void marksFailedAtMaximumAttempts() {
        OutboxEvent event = claimed("pod-a", 2);
        given(outboxEventRepository.findByIdForUpdate(10L)).willReturn(Optional.of(event));

        stateService.handleFailure(10L, "pod-a", 2, new RuntimeException("broker down"));

        assertThat(event.getStatus()).isEqualTo(OutboxEventStatus.FAILED);
        assertThat(event.getFailedAt()).isEqualTo(NOW);
        assertThat(event.getLastErrorCode()).isEqualTo(OutboxErrorCodes.KAFKA_PUBLISH_FAILED);
    }

    private static OutboxEvent claimed(String owner, int attemptCount) {
        OutboxEvent event = OutboxEvent.builder()
                .eventId(UUID.randomUUID())
                .aggregateType("AI_JOB")
                .aggregateId(10L)
                .topic(AiKafkaTopics.REQUEST)
                .messageKey("42")
                .eventType(AiEventTypes.AI_RESPONSE_REQUESTED)
                .eventVersion((short) 1)
                .eventBody(JsonNodeFactory.instance.objectNode())
                .status(OutboxEventStatus.PUBLISHING)
                .attemptCount(attemptCount)
                .availableAt(NOW)
                .lockedBy(owner)
                .lockedUntil(NOW.plusMinutes(1))
                .build();
        ReflectionTestUtils.setField(event, "outboxId", 10L);
        return event;
    }
}
