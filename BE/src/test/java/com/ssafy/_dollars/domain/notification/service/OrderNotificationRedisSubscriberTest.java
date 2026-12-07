package com.ssafy._dollars.domain.notification.service;

import com.ssafy._dollars.domain.order.service.OrderNotificationPublisherProperties;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.connection.Message;

import java.nio.charset.StandardCharsets;

import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;

class OrderNotificationRedisSubscriberTest {

    @Test
    void sendsOrderEventToTheLocalUsersSseConnection() {
        tools.jackson.databind.ObjectMapper mapper = new tools.jackson.databind.ObjectMapper();
        SseEmitterRegistry registry = mock(SseEmitterRegistry.class);
        OrderNotificationPublisherProperties properties = properties();
        OrderNotificationRedisSubscriber subscriber = new OrderNotificationRedisSubscriber(mapper, registry, properties);
        Message message = mock(Message.class);
        String payload = """
                {"eventId":"7f4f2e7a-5bd6-4b5e-b6d8-2f4a9d8cae65","orderId":11,"approvalId":"approval-1",
                 "userId":7,"stateVersion":3,"eventType":"ORDER_STATE_CHANGED","payloadVersion":1,
                 "status":"FILLED","requestedQuantity":2,"filledQuantity":2,"brokerRemainingQuantity":0,
                 "brokerCanceledQuantity":null,"filledNotional":2374,"averageFillPrice":1187.0000,
                 "side":"BUY","orderType":"MARKET","chatId":10,"messageId":502}
                """.replaceAll("\\s+", "");
        org.mockito.BDDMockito.given(message.getBody()).willReturn(payload.getBytes(StandardCharsets.UTF_8));
        org.mockito.BDDMockito.given(registry.send(eq(7L), eq("order-state-event"), eq("7f4f2e7a-5bd6-4b5e-b6d8-2f4a9d8cae65"), any()))
                .willReturn(true);

        subscriber.onMessage(message, null);

        verify(registry).send(eq(7L), eq("order-state-event"),
                eq("7f4f2e7a-5bd6-4b5e-b6d8-2f4a9d8cae65"), any());
    }

    @Test
    void malformedPayloadIsDroppedWithoutThrowing() {
        OrderNotificationRedisSubscriber subscriber = new OrderNotificationRedisSubscriber(
                new tools.jackson.databind.ObjectMapper(),
                mock(SseEmitterRegistry.class),
                properties()
        );
        Message message = mock(Message.class);
        org.mockito.BDDMockito.given(message.getBody()).willReturn("not-json".getBytes(StandardCharsets.UTF_8));

        subscriber.onMessage(message, null);
    }

    private static OrderNotificationPublisherProperties properties() {
        return new OrderNotificationPublisherProperties(
                true, true, true, "pod-a", "order.notifications", "order-state-event", 500, 50,
                java.time.Duration.ofSeconds(30), 10,
                java.time.Duration.ofSeconds(1), java.time.Duration.ofSeconds(30)
        );
    }
}
