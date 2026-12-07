package com.ssafy._dollars.domain.chat.notification;

import java.nio.charset.StandardCharsets;

import com.ssafy._dollars.domain.notification.service.SseEmitterRegistry;

import org.springframework.data.redis.connection.Message;
import org.springframework.data.redis.connection.MessageListener;
import org.springframework.stereotype.Component;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import tools.jackson.databind.ObjectMapper;

@Slf4j
@Component
@RequiredArgsConstructor
public class AiChatNotificationRedisSubscriber implements MessageListener {

    private final ObjectMapper objectMapper;
    private final SseEmitterRegistry sseEmitterRegistry;
    private final AiNotificationProperties properties;

    @Override
    public void onMessage(Message message, byte[] pattern) {
        try {
            String raw = new String(message.getBody(), StandardCharsets.UTF_8);
            AiChatNotification notification = objectMapper.readValue(raw, AiChatNotification.class);
            boolean delivered = sseEmitterRegistry.send(
                    notification.userId(),
                    properties.sseEventName(),
                    notification.eventId().toString(),
                    notification
            );
            if (delivered) {
                log.atDebug()
                        .addKeyValue("event", "ai_notification_sse_delivered")
                        .addKeyValue("eventId", notification.eventId())
                        .addKeyValue("eventType", notification.eventType())
                        .addKeyValue("userId", notification.userId())
                        .addKeyValue("chatId", notification.chatId())
                        .addKeyValue("aiJobId", notification.aiJobId())
                        .log("AI notification delivered to local SSE");
            }
        } catch (Exception exception) {
            log.atWarn()
                    .addKeyValue("event", "ai_notification_subscriber_failed")
                    .addKeyValue("reason", exception.getClass().getSimpleName())
                    .log("Malformed or invalid AI notification dropped");
        }
    }
}
