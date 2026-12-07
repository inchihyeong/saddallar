package com.ssafy._dollars.domain.order.service;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.core.StringRedisTemplate;

import java.time.Duration;
import java.util.UUID;

import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;

class OrderNotificationRedisPublisherTest {

    @Test
    void publishesTheDurablePayloadToTheOrderChannel() {
        StringRedisTemplate redis = mock(StringRedisTemplate.class);
        OrderNotificationPublisherProperties properties = new OrderNotificationPublisherProperties(
                true, true, true, "pod-a", "order.notifications", "order-state-event", 500, 50,
                Duration.ofSeconds(30), 10, Duration.ofSeconds(1), Duration.ofSeconds(30)
        );
        ClaimedOrderNotification notification = new ClaimedOrderNotification(
                1L, UUID.randomUUID(), 11L, 7L, 3L, "ORDER_STATE_CHANGED", (short) 1,
                JsonNodeFactory.instance.objectNode().put("eventId", "event-1"),
                UUID.randomUUID(), "pod-a", 1
        );
        OrderNotificationRedisPublisher publisher = new OrderNotificationRedisPublisher(redis, properties);

        publisher.publish(notification);

        verify(redis).convertAndSend(eq("order.notifications"),
                eq(notification.payload().toString()));
    }
}
