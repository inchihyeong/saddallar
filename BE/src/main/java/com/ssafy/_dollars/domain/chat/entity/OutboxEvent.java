package com.ssafy._dollars.domain.chat.entity;

import java.time.LocalDateTime;
import java.util.Objects;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;

import org.hibernate.annotations.JdbcTypeCode;
import org.hibernate.type.SqlTypes;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EntityListeners;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Builder;
import lombok.Getter;
import lombok.NoArgsConstructor;
import org.springframework.data.annotation.CreatedDate;
import org.springframework.data.jpa.domain.support.AuditingEntityListener;

@Entity
@Table(name = "outbox_events")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
@EntityListeners(AuditingEntityListener.class)
public class OutboxEvent {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "outbox_id")
    private Long outboxId;

    @Column(name = "event_id", nullable = false, unique = true)
    private UUID eventId;

    @Column(name = "aggregate_type", nullable = false, length = 50)
    private String aggregateType;

    @Column(name = "aggregate_id", nullable = false)
    private Long aggregateId;

    @Column(name = "topic", nullable = false, length = 100)
    private String topic;

    @Column(name = "message_key", nullable = false, length = 100)
    private String messageKey;

    @Column(name = "event_type", nullable = false, length = 64)
    private String eventType;

    @Column(name = "event_version", nullable = false)
    private Short eventVersion;

    @JdbcTypeCode(SqlTypes.JSON)
    @Column(name = "event_body", nullable = false, columnDefinition = "jsonb")
    private JsonNode eventBody;

    @Enumerated(EnumType.STRING)
    @Column(name = "status", nullable = false, length = 20)
    private OutboxEventStatus status;

    @Column(name = "attempt_count", nullable = false)
    private Integer attemptCount;

    @Column(name = "available_at", nullable = false)
    private LocalDateTime availableAt;

    @Column(name = "locked_by", length = 128)
    private String lockedBy;

    @Column(name = "locked_until")
    private LocalDateTime lockedUntil;

    @Column(name = "last_error_code", length = 64)
    private String lastErrorCode;

    @CreatedDate
    @Column(name = "created_at", nullable = false, updatable = false)
    private LocalDateTime createdAt;

    @Column(name = "published_at")
    private LocalDateTime publishedAt;

    @Column(name = "failed_at")
    private LocalDateTime failedAt;

    @Builder
    private OutboxEvent(
            UUID eventId,
            String aggregateType,
            Long aggregateId,
            String topic,
            String messageKey,
            String eventType,
            Short eventVersion,
            JsonNode eventBody,
            OutboxEventStatus status,
            Integer attemptCount,
            LocalDateTime availableAt,
            String lockedBy,
            LocalDateTime lockedUntil,
            String lastErrorCode,
            LocalDateTime publishedAt,
            LocalDateTime failedAt
    ) {
        this.eventId = Objects.requireNonNull(eventId, "eventId");
        this.aggregateType = Objects.requireNonNull(aggregateType, "aggregateType");
        this.aggregateId = Objects.requireNonNull(aggregateId, "aggregateId");
        this.topic = Objects.requireNonNull(topic, "topic");
        this.messageKey = Objects.requireNonNull(messageKey, "messageKey");
        this.eventType = Objects.requireNonNull(eventType, "eventType");
        this.eventVersion = Objects.requireNonNull(eventVersion, "eventVersion");
        if (eventVersion <= 0) {
            throw new IllegalArgumentException("eventVersion must be positive");
        }
        this.eventBody = copyBody(eventBody);
        this.status = status == null ? OutboxEventStatus.PENDING : status;
        this.attemptCount = attemptCount == null ? 0 : attemptCount;
        if (this.attemptCount < 0) {
            throw new IllegalArgumentException("attemptCount must not be negative");
        }
        this.availableAt = Objects.requireNonNull(availableAt, "availableAt");
        this.lockedBy = lockedBy;
        this.lockedUntil = lockedUntil;
        this.lastErrorCode = lastErrorCode;
        this.publishedAt = publishedAt;
        this.failedAt = failedAt;
        validateStateShape();
    }

    public JsonNode getEventBody() {
        return copyBody(eventBody);
    }

    public void claim(String workerId, LocalDateTime lockUntil) {
        requireStatus(OutboxEventStatus.PENDING);
        if (workerId == null || workerId.isBlank() || lockUntil == null) {
            throw new IllegalArgumentException("workerId and lockUntil are required");
        }
        status = OutboxEventStatus.PUBLISHING;
        lockedBy = workerId;
        lockedUntil = lockUntil;
        // attemptCount also acts as the claim generation for stale publisher fencing.
        attemptCount++;
    }

    public void reclaimExpired(
            String workerId,
            LocalDateTime now,
            LocalDateTime lockUntil
    ) {
        requireStatus(OutboxEventStatus.PUBLISHING);
        Objects.requireNonNull(now, "now");
        if (lockedUntil == null || lockedUntil.isAfter(now)) {
            throw new IllegalStateException("outbox event lease has not expired");
        }
        if (workerId == null || workerId.isBlank() || lockUntil == null) {
            throw new IllegalArgumentException("workerId and lockUntil are required");
        }
        if (!lockUntil.isAfter(now)) {
            throw new IllegalArgumentException("lockUntil must be after now");
        }
        lockedBy = workerId;
        lockedUntil = lockUntil;
        // attemptCount also acts as the claim generation for stale publisher fencing.
        attemptCount++;
    }

    public void markPublished(LocalDateTime publishedAt) {
        requireStatus(OutboxEventStatus.PUBLISHING);
        this.publishedAt = Objects.requireNonNull(publishedAt, "publishedAt");
        lockedBy = null;
        lockedUntil = null;
        failedAt = null;
        lastErrorCode = null;
        status = OutboxEventStatus.PUBLISHED;
    }

    public void releaseForRetry(LocalDateTime availableAt, String errorCode) {
        requireStatus(OutboxEventStatus.PUBLISHING);
        this.availableAt = Objects.requireNonNull(availableAt, "availableAt");
        lockedBy = null;
        lockedUntil = null;
        publishedAt = null;
        failedAt = null;
        lastErrorCode = errorCode;
        status = OutboxEventStatus.PENDING;
    }

    public void markFailed(LocalDateTime failedAt, String errorCode) {
        requireStatus(OutboxEventStatus.PUBLISHING);
        this.failedAt = Objects.requireNonNull(failedAt, "failedAt");
        lockedBy = null;
        lockedUntil = null;
        publishedAt = null;
        lastErrorCode = errorCode;
        status = OutboxEventStatus.FAILED;
    }

    private void requireStatus(OutboxEventStatus expected) {
        if (status != expected) {
            throw new IllegalStateException("outbox event state transition is not allowed");
        }
    }

    private void validateStateShape() {
        boolean valid = switch (status) {
            case PENDING -> lockedBy == null && lockedUntil == null && publishedAt == null && failedAt == null;
            case PUBLISHING -> lockedBy != null && !lockedBy.isBlank()
                    && lockedUntil != null && publishedAt == null && failedAt == null;
            case PUBLISHED -> lockedBy == null && lockedUntil == null && publishedAt != null && failedAt == null;
            case FAILED -> lockedBy == null && lockedUntil == null && publishedAt == null && failedAt != null;
        };
        if (!valid) {
            throw new IllegalArgumentException("invalid outbox event state");
        }
    }

    private static JsonNode copyBody(JsonNode value) {
        return value == null ? JsonNodeFactory.instance.objectNode() : value.deepCopy();
    }
}
