package com.ssafy._dollars.domain.chat.notification;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "ai.notifications")
public record AiNotificationProperties(
        boolean enabled,
        String redisChannel,
        String sseEventName
) {
}
