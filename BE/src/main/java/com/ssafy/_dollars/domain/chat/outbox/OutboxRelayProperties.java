package com.ssafy._dollars.domain.chat.outbox;

import org.springframework.boot.context.properties.ConfigurationProperties;

import java.time.Duration;
import java.util.Objects;

@ConfigurationProperties(prefix = "ai.outbox.relay")
public record OutboxRelayProperties(
        boolean enabled,
        String instanceId,
        long pollDelayMs,
        int batchSize,
        Duration leaseDuration,
        Duration publishTimeout,
        int maxAttempts,
        Duration baseBackoff,
        Duration maxBackoff
) {
    public OutboxRelayProperties {
        if (instanceId == null || instanceId.isBlank()) {
            throw new IllegalArgumentException("instanceId must not be blank");
        }
        if (pollDelayMs <= 0 || batchSize <= 0 || maxAttempts <= 0) {
            throw new IllegalArgumentException("relay numeric properties must be positive");
        }
        leaseDuration = Objects.requireNonNull(leaseDuration, "leaseDuration");
        publishTimeout = Objects.requireNonNull(publishTimeout, "publishTimeout");
        baseBackoff = Objects.requireNonNull(baseBackoff, "baseBackoff");
        maxBackoff = Objects.requireNonNull(maxBackoff, "maxBackoff");
        if (leaseDuration.isZero() || leaseDuration.isNegative()
                || publishTimeout.isZero() || publishTimeout.isNegative()
                || baseBackoff.isZero() || baseBackoff.isNegative()
                || maxBackoff.isZero() || maxBackoff.isNegative()
                || maxBackoff.compareTo(baseBackoff) < 0
                || publishTimeout.compareTo(leaseDuration) >= 0) {
            throw new IllegalArgumentException("relay durations are invalid");
        }
    }
}
