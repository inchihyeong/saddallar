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
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Builder;
import lombok.Getter;
import lombok.NoArgsConstructor;

@Entity
@Table(name = "ai_job_events")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class AiJobEvent {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "ai_job_event_id")
    private Long aiJobEventId;

    @Column(name = "event_id", nullable = false, unique = true)
    private UUID eventId;

    @Column(name = "ai_job_id", nullable = false)
    private Long aiJobId;

    @Column(name = "execution_id")
    private UUID executionId;

    @Column(name = "event_type", nullable = false, length = 64)
    private String eventType;

    @Column(name = "event_version", nullable = false)
    private Short eventVersion;

    @Column(name = "producer", nullable = false, length = 32)
    private String producer;

    @Column(name = "sequence_no")
    private Integer sequenceNo;

    @Column(name = "tool_call_id")
    private UUID toolCallId;

    @Column(name = "tool_code", length = 100)
    private String toolCode;

    @Column(name = "public_message", length = 500)
    private String publicMessage;

    @JdbcTypeCode(SqlTypes.JSON)
    @Column(name = "payload", nullable = false, columnDefinition = "jsonb")
    private JsonNode payload;

    @Column(name = "occurred_at", nullable = false)
    private LocalDateTime occurredAt;

    @Column(name = "recorded_at", nullable = false)
    private LocalDateTime recordedAt;

    @Builder
    private AiJobEvent(
            UUID eventId,
            Long aiJobId,
            UUID executionId,
            String eventType,
            Short eventVersion,
            String producer,
            Integer sequenceNo,
            UUID toolCallId,
            String toolCode,
            String publicMessage,
            JsonNode payload,
            LocalDateTime occurredAt,
            LocalDateTime recordedAt
    ) {
        this.eventId = Objects.requireNonNull(eventId, "eventId");
        this.aiJobId = Objects.requireNonNull(aiJobId, "aiJobId");
        this.executionId = executionId;
        this.eventType = Objects.requireNonNull(eventType, "eventType");
        this.eventVersion = Objects.requireNonNull(eventVersion, "eventVersion");
        if (eventVersion <= 0) {
            throw new IllegalArgumentException("eventVersion must be positive");
        }
        this.producer = Objects.requireNonNull(producer, "producer");
        this.sequenceNo = sequenceNo;
        if (sequenceNo != null && sequenceNo <= 0) {
            throw new IllegalArgumentException("sequenceNo must be positive");
        }
        this.toolCallId = toolCallId;
        this.toolCode = toolCode;
        this.publicMessage = publicMessage;
        this.payload = copyPayload(payload);
        this.occurredAt = Objects.requireNonNull(occurredAt, "occurredAt");
        this.recordedAt = Objects.requireNonNull(recordedAt, "recordedAt");
    }

    public JsonNode getPayload() {
        return copyPayload(payload);
    }

    private static JsonNode copyPayload(JsonNode value) {
        return value == null ? JsonNodeFactory.instance.objectNode() : value.deepCopy();
    }
}
