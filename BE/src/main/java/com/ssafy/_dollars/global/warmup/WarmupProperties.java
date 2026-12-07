package com.ssafy._dollars.global.warmup;

import org.springframework.boot.context.properties.ConfigurationProperties;

import java.time.Duration;

@ConfigurationProperties(prefix = "app.warmup")
public record WarmupProperties(boolean enabled, Duration duration, int concurrency, String path) {
    public WarmupProperties {
        if (duration == null || duration.isNegative() || duration.isZero()) {
            duration = Duration.ofSeconds(20);
        }
        if (concurrency <= 0) {
            concurrency = 4;
        }
        if (path == null || path.isBlank()) {
            path = "/api/v1/chats";
        }
    }
}
