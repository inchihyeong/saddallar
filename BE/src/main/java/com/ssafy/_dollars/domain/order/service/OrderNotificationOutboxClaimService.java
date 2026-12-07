package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.OrderNotificationOutbox;
import com.ssafy._dollars.domain.order.entity.OrderNotificationOutboxStatus;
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
import java.time.Instant;
import java.util.List;
import java.util.UUID;

@Slf4j
@Service
public class OrderNotificationOutboxClaimService {

    private final OrderNotificationOutboxRepository repository;
    private final OrderNotificationPublisherProperties properties;
    private final Clock clock;
    private final Counter claimedCounter;
    private final Counter recoveredCounter;

    @Autowired
    public OrderNotificationOutboxClaimService(
            OrderNotificationOutboxRepository repository,
            OrderNotificationPublisherProperties properties,
            Clock clock,
            MeterRegistry meterRegistry
    ) {
        this.repository = repository;
        this.properties = properties;
        this.clock = clock;
        this.claimedCounter = Counter.builder("order.notification.claimed").register(meterRegistry);
        this.recoveredCounter = Counter.builder("order.notification.recovered").register(meterRegistry);
    }

    public OrderNotificationOutboxClaimService(
            OrderNotificationOutboxRepository repository,
            OrderNotificationPublisherProperties properties,
            Clock clock
    ) {
        this(repository, properties, clock, new SimpleMeterRegistry());
    }

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public List<ClaimedOrderNotification> claim() {
        return claim(properties.batchSize(), clock.instant());
    }

    /** Testable/operational primitive with an explicit claim time and batch bound. */
    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public List<ClaimedOrderNotification> claim(int batchSize, Instant now) {
        if (batchSize <= 0 || now == null) {
            throw new IllegalArgumentException("batchSize and now are required");
        }
        Instant lockedUntil = now.plus(properties.leaseDuration());
        return repository.findClaimableForUpdate(now, batchSize).stream()
                .map(outbox -> claimOne(outbox, now, lockedUntil))
                .toList();
    }

    private ClaimedOrderNotification claimOne(OrderNotificationOutbox outbox, Instant now, Instant lockedUntil) {
        boolean recovered = outbox.getStatus() == OrderNotificationOutboxStatus.PUBLISHING;
        if (recovered) {
            outbox.recoverExpired(now);
            recoveredCounter.increment();
            log.atInfo()
                    .addKeyValue("event", "order_notification_recovered")
                    .addKeyValue("eventId", outbox.getEventId())
                    .addKeyValue("orderId", outbox.getOrderId())
                    .log("Expired order notification lease recovered");
        }
        UUID token = UUID.randomUUID();
        outbox.claim(token, properties.instanceId(), lockedUntil, now);
        claimedCounter.increment();
        log.atDebug()
                .addKeyValue("event", "order_notification_claimed")
                .addKeyValue("eventId", outbox.getEventId())
                .addKeyValue("orderId", outbox.getOrderId())
                .addKeyValue("attemptCount", outbox.getAttemptCount())
                .addKeyValue("podId", properties.instanceId())
                .log("Order notification outbox claimed");
        return ClaimedOrderNotification.from(outbox);
    }
}
