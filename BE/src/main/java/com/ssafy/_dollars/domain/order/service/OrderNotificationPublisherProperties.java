package com.ssafy._dollars.domain.order.service;

import org.springframework.boot.context.properties.ConfigurationProperties;

import java.time.Duration;
import java.util.Objects;

@ConfigurationProperties(prefix = "ib.kis.order-notification")
public record OrderNotificationPublisherProperties(
        boolean publisherEnabled,
        boolean relayEnabled,
        boolean subscriberEnabled,
        String instanceId,
        String redisChannel,
        String sseEventName,
        long pollDelayMs,
        int batchSize,
        Duration leaseDuration,
        int maxAttempts,
        Duration retryBaseDelay,
        Duration retryMaxDelay
) {
    public OrderNotificationPublisherProperties {
        if (instanceId == null || instanceId.isBlank()
                || redisChannel == null || redisChannel.isBlank()
                || sseEventName == null || sseEventName.isBlank()) {
            throw new IllegalArgumentException("notification publisher identifiers must not be blank");
        }
        if (pollDelayMs <= 0 || batchSize <= 0 || maxAttempts <= 0) {
            throw new IllegalArgumentException("notification publisher numeric properties must be positive");
        }
        leaseDuration = Objects.requireNonNull(leaseDuration, "leaseDuration");
        retryBaseDelay = Objects.requireNonNull(retryBaseDelay, "retryBaseDelay");
        retryMaxDelay = Objects.requireNonNull(retryMaxDelay, "retryMaxDelay");
        if (leaseDuration.isZero() || leaseDuration.isNegative()
                || retryBaseDelay.isZero() || retryBaseDelay.isNegative()
                || retryMaxDelay.isZero() || retryMaxDelay.isNegative()
                || retryMaxDelay.compareTo(retryBaseDelay) < 0) {
            throw new IllegalArgumentException("notification publisher durations are invalid");
        }
    }
}
