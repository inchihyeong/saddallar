package com.ssafy._dollars.domain.chat.watchdog;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "ai.job-watchdog")
public record AiJobWatchdogProperties(
        boolean enabled,
        long fixedDelayMs,
        int batchSize
) {
    public AiJobWatchdogProperties {
        if (fixedDelayMs <= 0) {
            throw new IllegalArgumentException("watchdog fixedDelayMs must be positive");
        }
        if (batchSize <= 0) {
            throw new IllegalArgumentException("watchdog batchSize must be positive");
        }
    }
}
