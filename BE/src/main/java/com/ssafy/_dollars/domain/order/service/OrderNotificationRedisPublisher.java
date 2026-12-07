package com.ssafy._dollars.domain.order.service;

import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Service;

/** Publishes already-committed outbox payloads only; it never owns a database transaction. */
@Service
@ConditionalOnProperty(
        prefix = "ib.kis.order-notification",
        name = "relay-enabled",
        havingValue = "true"
)
public class OrderNotificationRedisPublisher {

    private final StringRedisTemplate redisTemplate;
    private final OrderNotificationPublisherProperties properties;

    public OrderNotificationRedisPublisher(
            StringRedisTemplate redisTemplate,
            OrderNotificationPublisherProperties properties
    ) {
        this.redisTemplate = redisTemplate;
        this.properties = properties;
    }

    public void publish(ClaimedOrderNotification notification) {
        redisTemplate.convertAndSend(properties.redisChannel(), notification.payload().toString());
    }
}
