package com.ssafy._dollars.domain.order.service;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.ssafy._dollars.domain.order.entity.OrderNotificationOutbox;
import com.ssafy._dollars.domain.order.entity.OrderNotificationOutboxStatus;
import com.ssafy._dollars.domain.order.repository.OrderNotificationOutboxRepository;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Optional;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.mock;

class OrderNotificationOutboxStateServiceTest {

    private static final Instant NOW = Instant.parse("2026-09-23T01:00:00Z");

    @Test
    void stalePublishSuccessDoesNotChangeTheCurrentClaim() {
        OrderNotificationOutboxRepository repository = mock(OrderNotificationOutboxRepository.class);
        OrderNotificationOutbox outbox = pending();
        UUID currentToken = UUID.randomUUID();
        outbox.claim(currentToken, "pod-b", NOW.plusSeconds(30), NOW);
        ClaimedOrderNotification stale = ClaimedOrderNotification.from(
                claimedCopy(outbox, UUID.randomUUID(), "pod-a")
        );
        given(repository.findByIdForUpdate(outbox.getId())).willReturn(Optional.of(outbox));

        OrderNotificationOutboxStateService service = service(repository);

        assertThat(service.markPublished(stale)).isFalse();
        assertThat(outbox.getStatus()).isEqualTo(OrderNotificationOutboxStatus.PUBLISHING);
        assertThat(outbox.getClaimToken()).isEqualTo(currentToken);
    }

    @Test
    void redisFailureReleasesCurrentClaimWithBackoff() {
        OrderNotificationOutboxRepository repository = mock(OrderNotificationOutboxRepository.class);
        OrderNotificationOutbox outbox = pending();
        UUID token = UUID.randomUUID();
        outbox.claim(token, "pod-a", NOW.plusSeconds(30), NOW);
        ClaimedOrderNotification claimed = ClaimedOrderNotification.from(outbox);
        given(repository.findByIdForUpdate(outbox.getId())).willReturn(Optional.of(outbox));

        OrderNotificationOutboxStateService service = service(repository);

        assertThat(service.handleFailure(claimed, new IllegalStateException("redis down"))).isTrue();
        assertThat(outbox.getStatus()).isEqualTo(OrderNotificationOutboxStatus.PENDING);
        assertThat(outbox.getClaimToken()).isNull();
        assertThat(outbox.getNextAttemptAt()).isEqualTo(NOW.plusSeconds(1));
        assertThat(outbox.getLastErrorCode()).isEqualTo("REDIS_PUBLISH_FAILED");
    }

    private static OrderNotificationOutboxStateService service(OrderNotificationOutboxRepository repository) {
        return new OrderNotificationOutboxStateService(
                repository,
                new OrderNotificationPublisherProperties(
                        true, true, true, "pod-a", "order.notifications", "order-state-event", 500, 50,
                        Duration.ofSeconds(30), 10, Duration.ofSeconds(1), Duration.ofSeconds(30)
                ),
                Clock.fixed(NOW, ZoneOffset.UTC)
        );
    }

    private static OrderNotificationOutbox pending() {
        return OrderNotificationOutbox.pending(
                UUID.randomUUID(), 11L, 7L, 3L,
                OrderNotificationOutbox.EVENT_TYPE_ORDER_STATE_CHANGED,
                OrderNotificationOutbox.PAYLOAD_VERSION,
                JsonNodeFactory.instance.objectNode(), NOW
        );
    }

    private static OrderNotificationOutbox claimedCopy(
            OrderNotificationOutbox source,
            UUID token,
            String owner
    ) {
        OrderNotificationOutbox copy = OrderNotificationOutbox.pending(
                source.getEventId(), source.getOrderId(), source.getUserId(), source.getStateVersion(),
                source.getEventType(), source.getPayloadVersion(), source.getPayload(), NOW
        );
        copy.claim(token, owner, NOW.plusSeconds(30), NOW);
        return copy;
    }
}
