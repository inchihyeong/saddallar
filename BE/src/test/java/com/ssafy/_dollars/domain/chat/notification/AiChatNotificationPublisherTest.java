package com.ssafy._dollars.domain.chat.notification;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.Instant;
import java.util.UUID;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.StringRedisTemplate;

import tools.jackson.databind.ObjectMapper;

@ExtendWith(MockitoExtension.class)
class AiChatNotificationPublisherTest {

    @Mock
    private StringRedisTemplate redisTemplate;

    @Mock
    private AiNotificationProperties properties;

    private AiChatNotificationPublisher publisher;

    @BeforeEach
    void setUp() {
        publisher = new AiChatNotificationPublisher(
                redisTemplate,
                new ObjectMapper(),
                properties
        );
    }

    @Test
    void publishesPublicSafeNotificationToConfiguredChannel() throws Exception {
        when(properties.enabled()).thenReturn(true);
        when(properties.redisChannel()).thenReturn("ai.chat.notifications");
        when(redisTemplate.convertAndSend(eq("ai.chat.notifications"), org.mockito.ArgumentMatchers.any()))
                .thenReturn(1L);

        AiChatNotification notification = notification();
        publisher.publish(notification);

        ArgumentCaptor<String> payload = ArgumentCaptor.forClass(String.class);
        verify(redisTemplate).convertAndSend(eq("ai.chat.notifications"), payload.capture());
        assertThat(new ObjectMapper().readTree(payload.getValue()).get("eventType").asText())
                .isEqualTo("AI_JOB_COMPLETED");
        assertThat(payload.getValue()).doesNotContain("finalAnswer", "context", "raw payload");
    }

    @Test
    void disabledPublisherDoesNotTouchRedis() {
        when(properties.enabled()).thenReturn(false);

        publisher.publish(notification());

        verify(redisTemplate, never()).convertAndSend(org.mockito.ArgumentMatchers.anyString(),
                org.mockito.ArgumentMatchers.any());
    }

    private static AiChatNotification notification() {
        return new AiChatNotification(
                UUID.fromString("11111111-1111-1111-1111-111111111111"),
                "AI_JOB_COMPLETED",
                1L,
                42L,
                100L,
                UUID.fromString("22222222-2222-2222-2222-222222222222"),
                2L,
                "COMPLETED",
                500L,
                null,
                null,
                null,
                null,
                Instant.parse("2026-09-18T07:00:00Z")
        );
    }
}
