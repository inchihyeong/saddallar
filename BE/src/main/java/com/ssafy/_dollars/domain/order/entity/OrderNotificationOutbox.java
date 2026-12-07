package com.ssafy._dollars.domain.order.entity;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.PrePersist;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;
import org.hibernate.annotations.JdbcTypeCode;
import org.hibernate.type.SqlTypes;

import java.time.Instant;
import java.util.Objects;
import java.util.UUID;

@Entity
@Table(name = "order_notification_outbox")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class OrderNotificationOutbox {

    public static final String EVENT_TYPE_ORDER_STATE_CHANGED = "ORDER_STATE_CHANGED";
    public static final short PAYLOAD_VERSION = 1;

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "order_notification_outbox_id")
    private Long id;

    @Column(name = "event_id", nullable = false, unique = true)
    private UUID eventId;

    @Column(name = "order_id", nullable = false)
    private Long orderId;

    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Column(name = "state_version", nullable = false)
    private Long stateVersion;

    @Column(name = "event_type", nullable = false, length = 64)
    private String eventType;

    @Column(name = "payload_version", nullable = false)
    private Short payloadVersion;

    @JdbcTypeCode(SqlTypes.JSON)
    @Column(name = "payload", nullable = false, columnDefinition = "jsonb")
    private JsonNode payload;

    @Enumerated(EnumType.STRING)
    @Column(name = "status", nullable = false, length = 16)
    private OrderNotificationOutboxStatus status;

    @Column(name = "attempt_count", nullable = false)
    private Integer attemptCount;

    @Column(name = "claim_token")
    private UUID claimToken;

    @Column(name = "locked_by", length = 128)
    private String lockedBy;

    @Column(name = "locked_until")
    private Instant lockedUntil;

    @Column(name = "next_attempt_at", nullable = false)
    private Instant nextAttemptAt;

    @Column(name = "last_error_code", length = 64)
    private String lastErrorCode;

    @Column(name = "created_at", nullable = false, updatable = false)
    private Instant createdAt;

    @Column(name = "published_at")
    private Instant publishedAt;

    @Column(name = "failed_at")
    private Instant failedAt;

    public static OrderNotificationOutbox pending(
            UUID eventId,
            Long orderId,
            Long userId,
            Long stateVersion,
            String eventType,
            short payloadVersion,
            JsonNode payload,
            Instant now
    ) {
        if (eventId == null || orderId == null || userId == null || stateVersion == null
                || eventType == null || payload == null || now == null) {
            throw new IllegalArgumentException("outbox event fields are required");
        }
        OrderNotificationOutbox outbox = new OrderNotificationOutbox();
        outbox.eventId = eventId;
        outbox.orderId = orderId;
        outbox.userId = userId;
        outbox.stateVersion = stateVersion;
        outbox.eventType = eventType;
        outbox.payloadVersion = payloadVersion;
        outbox.payload = payload;
        outbox.status = OrderNotificationOutboxStatus.PENDING;
        outbox.attemptCount = 0;
        outbox.nextAttemptAt = now;
        outbox.createdAt = now;
        return outbox;
    }

    public void claim(UUID claimToken, String lockedBy, Instant lockedUntil, Instant now) {
        if (status != OrderNotificationOutboxStatus.PENDING) {
            throw new IllegalStateException("only pending notification can be claimed");
        }
        if (claimToken == null || lockedBy == null || lockedBy.isBlank()
                || lockedUntil == null || now == null || !lockedUntil.isAfter(now)) {
            throw new IllegalArgumentException("notification claim fields are required");
        }
        status = OrderNotificationOutboxStatus.PUBLISHING;
        this.claimToken = claimToken;
        this.lockedBy = lockedBy;
        this.lockedUntil = lockedUntil;
        this.attemptCount = (attemptCount == null ? 0 : attemptCount) + 1;
        this.publishedAt = null;
        this.failedAt = null;
    }

    /** Returns an expired publishing lease to the durable pending state. */
    public void recoverExpired(Instant now) {
        if (status != OrderNotificationOutboxStatus.PUBLISHING) {
            throw new IllegalStateException("only publishing notification can be recovered");
        }
        if (now == null || lockedUntil == null || lockedUntil.isAfter(now)) {
            throw new IllegalStateException("notification lease has not expired");
        }
        status = OrderNotificationOutboxStatus.PENDING;
        claimToken = null;
        lockedBy = null;
        lockedUntil = null;
        nextAttemptAt = now;
        publishedAt = null;
        failedAt = null;
    }

    public boolean isClaimedBy(UUID token) {
        return status == OrderNotificationOutboxStatus.PUBLISHING
                && token != null && token.equals(claimToken);
    }

    public void markPublished(UUID token, Instant now) {
        requireCurrentClaim(token);
        publishedAt = Objects.requireNonNull(now, "publishedAt");
        claimToken = null;
        lockedBy = null;
        lockedUntil = null;
        failedAt = null;
        lastErrorCode = null;
        status = OrderNotificationOutboxStatus.PUBLISHED;
    }

    public void releaseForRetry(UUID token, Instant retryAt, String errorCode) {
        requireCurrentClaim(token);
        if (retryAt == null) {
            throw new IllegalArgumentException("retryAt is required");
        }
        status = OrderNotificationOutboxStatus.PENDING;
        claimToken = null;
        lockedBy = null;
        lockedUntil = null;
        nextAttemptAt = retryAt;
        lastErrorCode = errorCode;
        publishedAt = null;
        failedAt = null;
    }

    public void markFailed(UUID token, Instant failedAt, String errorCode) {
        requireCurrentClaim(token);
        this.failedAt = Objects.requireNonNull(failedAt, "failedAt");
        claimToken = null;
        lockedBy = null;
        lockedUntil = null;
        publishedAt = null;
        lastErrorCode = errorCode;
        status = OrderNotificationOutboxStatus.FAILED;
    }

    private void requireCurrentClaim(UUID token) {
        if (!isClaimedBy(token)) {
            throw new IllegalStateException("notification claim is stale");
        }
    }

    @PrePersist
    private void setPersistenceDefaults() {
        Instant now = Instant.now();
        if (status == null) {
            status = OrderNotificationOutboxStatus.PENDING;
        }
        if (attemptCount == null) {
            attemptCount = 0;
        }
        if (nextAttemptAt == null) {
            nextAttemptAt = now;
        }
        if (createdAt == null) {
            createdAt = now;
        }
    }
}
