package com.ssafy._dollars.domain.chat.notification;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.Instant;
import java.util.UUID;

import com.ssafy._dollars.domain.notification.service.SseEmitterRegistry;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.connection.Message;

import tools.jackson.databind.ObjectMapper;

@ExtendWith(MockitoExtension.class)
class AiChatNotificationRedisSubscriberTest {

    @Mock
    private SseEmitterRegistry sseEmitterRegistry;

    @Mock
    private AiNotificationProperties properties;

    @Mock
    private Message message;

    private AiChatNotificationRedisSubscriber subscriber;

    @BeforeEach
    void setUp() {
        subscriber = new AiChatNotificationRedisSubscriber(
                new ObjectMapper(),
                sseEmitterRegistry,
                properties
        );
        lenient().when(properties.sseEventName()).thenReturn("ai-chat-event");
    }

    @Test
    void routesValidNotificationToLocalSseWithEventId() throws Exception {
        AiChatNotification notification = notification();
        when(message.getBody()).thenReturn(new ObjectMapper().writeValueAsBytes(notification));
        when(sseEmitterRegistry.send(
                notification.userId(),
                "ai-chat-event",
                notification.eventId().toString(),
                notification
        )).thenReturn(true);

        subscriber.onMessage(message, null);

        verify(sseEmitterRegistry).send(
                notification.userId(),
                "ai-chat-event",
                notification.eventId().toString(),
                notification
        );
    }

    @Test
    void dropsMalformedRedisMessageWithoutPropagatingException() {
        when(message.getBody()).thenReturn("not-json".getBytes());

        subscriber.onMessage(message, null);

        verify(sseEmitterRegistry, never()).send(any(), any(), any(), any());
    }

    private static AiChatNotification notification() {
        return new AiChatNotification(
                UUID.fromString("11111111-1111-1111-1111-111111111111"),
                "AI_JOB_STARTED",
                1L,
                42L,
                100L,
                UUID.fromString("22222222-2222-2222-2222-222222222222"),
                1L,
                "PROCESSING",
                null,
                null,
                null,
                null,
                "처리 시작",
                Instant.parse("2026-09-18T07:00:00Z")
        );
    }
}
