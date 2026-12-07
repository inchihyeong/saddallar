package com.ssafy._dollars.domain.order.service;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Slf4j
@Component
@ConditionalOnProperty(
        prefix = "ib.kis.order-notification",
        name = "relay-enabled",
        havingValue = "true"
)
public class OrderNotificationOutboxRelayScheduler {

    private final OrderNotificationOutboxClaimService claimService;
    private final OrderNotificationRedisPublisher publisher;
    private final OrderNotificationOutboxStateService stateService;
    private final Counter publishedCounter;
    private final Counter failedCounter;

    public OrderNotificationOutboxRelayScheduler(
            OrderNotificationOutboxClaimService claimService,
            OrderNotificationRedisPublisher publisher,
            OrderNotificationOutboxStateService stateService,
            MeterRegistry meterRegistry
    ) {
        this.claimService = claimService;
        this.publisher = publisher;
        this.stateService = stateService;
        this.publishedCounter = Counter.builder("order.notification.published").register(meterRegistry);
        this.failedCounter = Counter.builder("order.notification.publish.failed").register(meterRegistry);
    }

    @Scheduled(
            fixedDelayString = "${ib.kis.order-notification.poll-delay-ms:500}",
            scheduler = "orderNotificationTaskScheduler"
    )
    public void relay() {
        try {
            claimService.claim().forEach(this::publishOne);
        } catch (RuntimeException exception) {
            log.atError()
                    .addKeyValue("event", "order_notification_relay_failed")
                    .addKeyValue("exceptionType", exception.getClass().getSimpleName())
                    .log("Order notification relay iteration failed");
        }
    }

    private void publishOne(ClaimedOrderNotification notification) {
        try {
            publisher.publish(notification);
        } catch (RuntimeException exception) {
            failedCounter.increment();
            try {
                stateService.handleFailure(notification, exception);
            } catch (RuntimeException stateException) {
                log.atError()
                        .addKeyValue("event", "order_notification_publish_state_update_failed")
                        .addKeyValue("eventId", notification.eventId())
                        .addKeyValue("orderId", notification.orderId())
                        .addKeyValue("exceptionType", stateException.getClass().getSimpleName())
                        .log("Order notification failure state could not be persisted");
            }
            return;
        }

        try {
            if (stateService.markPublished(notification)) {
                publishedCounter.increment();
            }
        } catch (RuntimeException stateException) {
            // Redis already accepted the event. Leave the durable claim for lease
            // recovery instead of misclassifying a database error as Redis failure.
            log.atError()
                    .addKeyValue("event", "order_notification_publish_state_update_failed")
                    .addKeyValue("eventId", notification.eventId())
                    .addKeyValue("orderId", notification.orderId())
                    .addKeyValue("exceptionType", stateException.getClass().getSimpleName())
                    .log("Order notification publish state could not be persisted");
        }
    }
}
