package com.ssafy._dollars.domain.order.entity;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class OrderNotificationOutboxTest {

    private static final Instant NOW = Instant.parse("2026-09-23T01:00:00Z");

    @Test
    void claimAndPublishUseTheSameToken() {
        OrderNotificationOutbox outbox = pending();
        UUID token = UUID.randomUUID();

        outbox.claim(token, "pod-a", NOW.plusSeconds(30), NOW);
        assertThat(outbox.getStatus()).isEqualTo(OrderNotificationOutboxStatus.PUBLISHING);
        assertThat(outbox.getAttemptCount()).isEqualTo(1);
        assertThat(outbox.isClaimedBy(token)).isTrue();

        outbox.markPublished(token, NOW.plusSeconds(1));

        assertThat(outbox.getStatus()).isEqualTo(OrderNotificationOutboxStatus.PUBLISHED);
        assertThat(outbox.getClaimToken()).isNull();
        assertThat(outbox.getLockedBy()).isNull();
        assertThat(outbox.getPublishedAt()).isEqualTo(NOW.plusSeconds(1));
    }

    @Test
    void staleTokenCannotCompleteOrScheduleRetry() {
        OrderNotificationOutbox outbox = pending();
        UUID current = UUID.randomUUID();
        UUID stale = UUID.randomUUID();
        outbox.claim(current, "pod-a", NOW.plusSeconds(30), NOW);

        assertThatThrownBy(() -> outbox.markPublished(stale, NOW.plusSeconds(1)))
                .isInstanceOf(IllegalStateException.class);
        assertThatThrownBy(() -> outbox.releaseForRetry(stale, NOW.plusSeconds(2), "REDIS_PUBLISH_FAILED"))
                .isInstanceOf(IllegalStateException.class);
        assertThat(outbox.getStatus()).isEqualTo(OrderNotificationOutboxStatus.PUBLISHING);
        assertThat(outbox.getClaimToken()).isEqualTo(current);
    }

    @Test
    void expiredLeaseRecoveryReturnsToPendingWithoutIncrementingAttempt() {
        OrderNotificationOutbox outbox = pending();
        UUID token = UUID.randomUUID();
        outbox.claim(token, "pod-a", NOW.plusSeconds(1), NOW);

        outbox.recoverExpired(NOW.plusSeconds(2));

        assertThat(outbox.getStatus()).isEqualTo(OrderNotificationOutboxStatus.PENDING);
        assertThat(outbox.getAttemptCount()).isEqualTo(1);
        assertThat(outbox.getClaimToken()).isNull();
        assertThat(outbox.getLockedBy()).isNull();
        assertThat(outbox.getNextAttemptAt()).isEqualTo(NOW.plusSeconds(2));
    }

    private static OrderNotificationOutbox pending() {
        return OrderNotificationOutbox.pending(
                UUID.randomUUID(),
                11L,
                7L,
                3L,
                OrderNotificationOutbox.EVENT_TYPE_ORDER_STATE_CHANGED,
                OrderNotificationOutbox.PAYLOAD_VERSION,
                JsonNodeFactory.instance.objectNode(),
                NOW
        );
    }
}
