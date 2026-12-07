package com.ssafy._dollars.domain.chat.notification;

import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Component;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import tools.jackson.databind.ObjectMapper;

@Slf4j
@Component
@RequiredArgsConstructor
public class AiChatNotificationPublisher {

    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;
    private final AiNotificationProperties properties;

    public void publish(AiChatNotification notification) {
        if (!properties.enabled()) {
            return;
        }

        try {
            String payload = objectMapper.writeValueAsString(notification);
            Long subscriberCount = redisTemplate.convertAndSend(
                    properties.redisChannel(),
                    payload
            );
            log.atInfo()
                    .addKeyValue("event", "ai_notification_published")
                    .addKeyValue("eventId", notification.eventId())
                    .addKeyValue("eventType", notification.eventType())
                    .addKeyValue("userId", notification.userId())
                    .addKeyValue("chatId", notification.chatId())
                    .addKeyValue("aiJobId", notification.aiJobId())
                    .addKeyValue("subscriberCount", subscriberCount)
                    .log("AI notification published");
        } catch (Exception exception) {
            throw new IllegalStateException("failed to publish AI notification", exception);
        }
    }
}
