package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.OrderNotificationOutbox;
import com.ssafy._dollars.domain.order.repository.OrderNotificationOutboxRepository;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Objects;
import java.util.UUID;

@Slf4j
@Service
public class OrderNotificationOutboxStateService {

    private static final String REDIS_PUBLISH_FAILED = "REDIS_PUBLISH_FAILED";

    private final OrderNotificationOutboxRepository repository;
    private final OrderNotificationPublisherProperties properties;
    private final Clock clock;
    private final Counter permanentFailureCounter;

    @Autowired
    public OrderNotificationOutboxStateService(
            OrderNotificationOutboxRepository repository,
            OrderNotificationPublisherProperties properties,
            Clock clock,
            MeterRegistry meterRegistry
    ) {
        this.repository = repository;
        this.properties = properties;
        this.clock = clock;
        this.permanentFailureCounter = Counter.builder("order.notification.failed.permanent")
                .register(meterRegistry);
    }

    public OrderNotificationOutboxStateService(
            OrderNotificationOutboxRepository repository,
            OrderNotificationPublisherProperties properties,
            Clock clock
    ) {
        this(repository, properties, clock, new SimpleMeterRegistry());
    }

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public boolean markPublished(ClaimedOrderNotification claimed) {
        return repository.findByIdForUpdate(claimed.outboxId())
                .map(outbox -> {
                    if (!outbox.isClaimedBy(claimed.claimToken())) {
                        logStale(outbox, claimed);
                        return false;
                    }
                    outbox.markPublished(claimed.claimToken(), clock.instant());
                    log.atInfo()
                            .addKeyValue("event", "order_notification_published")
                            .addKeyValue("eventId", outbox.getEventId())
                            .addKeyValue("orderId", outbox.getOrderId())
                            .addKeyValue("userId", outbox.getUserId())
                            .addKeyValue("stateVersion", outbox.getStateVersion())
                            .addKeyValue("attemptCount", outbox.getAttemptCount())
                            .addKeyValue("podId", claimed.lockedBy())
                            .log("Order notification published to Redis");
                    return true;
                }).orElse(false);
    }

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public boolean handleFailure(ClaimedOrderNotification claimed, Throwable failure) {
        Objects.requireNonNull(claimed, "claimed");
        return repository.findByIdForUpdate(claimed.outboxId())
                .map(outbox -> {
                    if (!outbox.isClaimedBy(claimed.claimToken())) {
                        logStale(outbox, claimed);
                        return false;
                    }
                    Instant now = clock.instant();
                    if (outbox.getAttemptCount() >= properties.maxAttempts()) {
                        outbox.markFailed(claimed.claimToken(), now, REDIS_PUBLISH_FAILED);
                        permanentFailureCounter.increment();
                        log.atError()
                                .addKeyValue("event", "order_notification_failed_permanent")
                                .addKeyValue("outboxId", outbox.getId())
                                .addKeyValue("eventId", outbox.getEventId())
                                .addKeyValue("orderId", outbox.getOrderId())
                                .addKeyValue("attemptCount", outbox.getAttemptCount())
                                .addKeyValue("lastErrorCode", REDIS_PUBLISH_FAILED)
                                .log("Order notification permanently failed after max attempts");
                    } else {
                        outbox.releaseForRetry(
                                claimed.claimToken(), now.plus(calculateBackoff(outbox.getAttemptCount())),
                                REDIS_PUBLISH_FAILED);
                    }
                    log.atWarn()
                            .addKeyValue("event", "order_notification_publish_failed")
                            .addKeyValue("eventId", outbox.getEventId())
                            .addKeyValue("orderId", outbox.getOrderId())
                            .addKeyValue("attemptCount", outbox.getAttemptCount())
                            .addKeyValue("podId", claimed.lockedBy())
                            .addKeyValue("exceptionType", failure == null ? "unknown" : failure.getClass().getSimpleName())
                            .log("Order notification Redis publish failed");
                    return true;
                }).orElse(false);
    }

    Duration calculateBackoff(int attemptCount) {
        int exponent = Math.min(Math.max(attemptCount - 1, 0), 20);
        long multiplier = 1L << exponent;
        Duration calculated;
        try {
            calculated = properties.retryBaseDelay().multipliedBy(multiplier);
        } catch (ArithmeticException exception) {
            calculated = properties.retryMaxDelay();
        }
        return calculated.compareTo(properties.retryMaxDelay()) > 0
                ? properties.retryMaxDelay() : calculated;
    }

    private void logStale(OrderNotificationOutbox outbox, ClaimedOrderNotification claimed) {
        log.atWarn()
                .addKeyValue("event", "order_notification_stale_result_ignored")
                .addKeyValue("eventId", outbox.getEventId())
                .addKeyValue("orderId", outbox.getOrderId())
                .addKeyValue("claimedAttempt", claimed.attemptCount())
                .addKeyValue("currentAttempt", outbox.getAttemptCount())
                .log("Stale order notification result ignored");
    }
}
