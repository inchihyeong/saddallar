package com.ssafy._dollars.domain.notification.service;

import lombok.extern.slf4j.Slf4j;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.redis.connection.Message;
import org.springframework.data.redis.connection.MessageListener;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import com.ssafy._dollars.domain.order.service.OrderNotificationPublisherProperties;
import tools.jackson.databind.ObjectMapper;

import java.nio.charset.StandardCharsets;

@Slf4j
@Component
@ConditionalOnProperty(
        prefix = "ib.kis.order-notification",
        name = "subscriber-enabled",
        havingValue = "true"
)
public class OrderNotificationRedisSubscriber implements MessageListener {

    private final ObjectMapper objectMapper;
    private final SseEmitterRegistry sseEmitterRegistry;
    private final OrderNotificationPublisherProperties properties;
    private final Counter sentCounter;
    private final Counter noConnectionCounter;

    @Autowired
    public OrderNotificationRedisSubscriber(
            ObjectMapper objectMapper,
            SseEmitterRegistry sseEmitterRegistry,
            OrderNotificationPublisherProperties properties,
            MeterRegistry meterRegistry
    ) {
        this.objectMapper = objectMapper;
        this.sseEmitterRegistry = sseEmitterRegistry;
        this.properties = properties;
        this.sentCounter = Counter.builder("order.notification.sse.sent").register(meterRegistry);
        this.noConnectionCounter = Counter.builder("order.notification.sse.no_connection")
                .register(meterRegistry);
    }

    public OrderNotificationRedisSubscriber(
            ObjectMapper objectMapper,
            SseEmitterRegistry sseEmitterRegistry,
            OrderNotificationPublisherProperties properties
    ) {
        this(objectMapper, sseEmitterRegistry, properties, new SimpleMeterRegistry());
    }

    @Override
    public void onMessage(Message message, byte[] pattern) {
        try {
            String raw = new String(message.getBody(), StandardCharsets.UTF_8);
            OrderNotificationPayload notification = objectMapper.readValue(raw, OrderNotificationPayload.class);
            boolean delivered = sseEmitterRegistry.send(
                    notification.userId(),
                    properties.sseEventName(),
                    notification.eventId().toString(),
                    notification
            );
            if (delivered) {
                sentCounter.increment();
            } else {
                noConnectionCounter.increment();
            }
            log.atDebug()
                    .addKeyValue("event", delivered
                            ? "order_notification_sse_sent"
                            : "order_notification_sse_skipped_no_connection")
                    .addKeyValue("eventId", notification.eventId())
                    .addKeyValue("orderId", notification.orderId())
                    .addKeyValue("userId", notification.userId())
                    .addKeyValue("stateVersion", notification.stateVersion())
                    .log(delivered
                            ? "Order notification delivered to local SSE"
                            : "No local SSE connection for order notification");
        } catch (Exception exception) {
            log.atWarn()
                    .addKeyValue("event", "order_notification_subscriber_failed")
                    .addKeyValue("exceptionType", exception.getClass().getSimpleName())
                    .log("Malformed order notification dropped");
        }
    }
}
