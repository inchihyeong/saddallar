package com.ssafy._dollars.domain.chat.entity;

import java.time.LocalDateTime;
import java.util.Objects;
import java.util.UUID;

import com.ssafy._dollars.global.entity.BaseTimeEntity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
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

@Entity
@Table(name = "ai_jobs")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class AiJob extends BaseTimeEntity {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "ai_job_id")
    private Long aiJobId;

    @Column(name = "chat_id", nullable = false)
    private Long chatId;

    @Column(name = "user_message_id", nullable = false)
    private Long userMessageId;

    @Column(name = "assistant_message_id")
    private Long assistantMessageId;

    @Column(name = "request_event_id", nullable = false)
    private UUID requestEventId;

    @Enumerated(EnumType.STRING)
    @Column(name = "status", nullable = false, length = 20)
    private AiJobStatus status;

    @Column(name = "deadline_at", nullable = false)
    private LocalDateTime deadlineAt;

    @Column(name = "started_at")
    private LocalDateTime startedAt;

    @Column(name = "last_activity_at", nullable = false)
    private LocalDateTime lastActivityAt;

    @Column(name = "finished_at")
    private LocalDateTime finishedAt;

    @Column(name = "terminal_code", length = 64)
    private String terminalCode;

    @Builder
    private AiJob(
            Long chatId,
            Long userMessageId,
            Long assistantMessageId,
            UUID requestEventId,
            AiJobStatus status,
            LocalDateTime deadlineAt,
            LocalDateTime startedAt,
            LocalDateTime lastActivityAt,
            LocalDateTime finishedAt,
            String terminalCode
    ) {
        this.chatId = Objects.requireNonNull(chatId, "chatId");
        this.userMessageId = Objects.requireNonNull(userMessageId, "userMessageId");
        this.assistantMessageId = assistantMessageId;
        this.requestEventId = Objects.requireNonNull(requestEventId, "requestEventId");
        this.status = Objects.requireNonNull(status, "status");
        this.deadlineAt = Objects.requireNonNull(deadlineAt, "deadlineAt");
        this.startedAt = startedAt;
        this.lastActivityAt = Objects.requireNonNull(lastActivityAt, "lastActivityAt");
        this.finishedAt = finishedAt;
        this.terminalCode = terminalCode;
        validateStateShape();
    }

    public static AiJob requested(
            Long chatId,
            Long userMessageId,
            UUID requestEventId,
            LocalDateTime deadlineAt,
            LocalDateTime requestedAt
    ) {
        Objects.requireNonNull(deadlineAt, "deadlineAt");
        Objects.requireNonNull(requestedAt, "requestedAt");
        if (!deadlineAt.isAfter(requestedAt)) {
            throw new IllegalArgumentException("deadlineAt must be after requestedAt");
        }
        return AiJob.builder()
                .chatId(chatId)
                .userMessageId(userMessageId)
                .requestEventId(requestEventId)
                .status(AiJobStatus.REQUESTED)
                .deadlineAt(deadlineAt)
                .lastActivityAt(requestedAt)
                .build();
    }

    public void markProcessing(LocalDateTime startedAt) {
        requireStatus(AiJobStatus.REQUESTED);
        this.startedAt = Objects.requireNonNull(startedAt, "startedAt");
        this.lastActivityAt = startedAt;
        this.status = AiJobStatus.PROCESSING;
    }

    public void complete(Long assistantMessageId, LocalDateTime finishedAt) {
        requireActive();
        this.assistantMessageId = Objects.requireNonNull(assistantMessageId, "assistantMessageId");
        this.finishedAt = Objects.requireNonNull(finishedAt, "finishedAt");
        this.terminalCode = null;
        this.lastActivityAt = finishedAt;
        this.status = AiJobStatus.COMPLETED;
    }

    public void fail(String terminalCode, LocalDateTime finishedAt) {
        transitionToTerminal(AiJobStatus.FAILED, terminalCode, finishedAt);
    }

    public void cancel(String terminalCode, LocalDateTime finishedAt) {
        transitionToTerminal(AiJobStatus.CANCELLED, terminalCode, finishedAt);
    }

    public void touch(LocalDateTime lastActivityAt) {
        requireActive();
        this.lastActivityAt = Objects.requireNonNull(lastActivityAt, "lastActivityAt");
    }

    public boolean isActive() {
        return status == AiJobStatus.REQUESTED || status == AiJobStatus.PROCESSING;
    }

    public boolean isTerminal() {
        return !isActive();
    }

    private void transitionToTerminal(
            AiJobStatus terminalStatus,
            String terminalCode,
            LocalDateTime finishedAt
    ) {
        requireActive();
        if (terminalCode == null || terminalCode.isBlank()) {
            throw new IllegalArgumentException("terminalCode must not be blank");
        }
        this.assistantMessageId = null;
        this.finishedAt = Objects.requireNonNull(finishedAt, "finishedAt");
        this.terminalCode = terminalCode;
        this.lastActivityAt = finishedAt;
        this.status = terminalStatus;
    }

    private void requireActive() {
        if (!isActive()) {
            throw new IllegalStateException("terminal AI job cannot transition");
        }
    }

    private void requireStatus(AiJobStatus expected) {
        if (status != expected) {
            throw new IllegalStateException("AI job state transition is not allowed");
        }
    }

    private void validateStateShape() {
        switch (status) {
            case REQUESTED -> requireState(
                    startedAt == null && assistantMessageId == null && finishedAt == null && terminalCode == null,
                    "invalid requested AI job state"
            );
            case PROCESSING -> requireState(
                    startedAt != null && assistantMessageId == null && finishedAt == null && terminalCode == null,
                    "invalid processing AI job state"
            );
            case COMPLETED -> requireState(
                    assistantMessageId != null && finishedAt != null && terminalCode == null,
                    "invalid completed AI job state"
            );
            case FAILED, CANCELLED -> requireState(
                    assistantMessageId == null && finishedAt != null && terminalCode != null && !terminalCode.isBlank(),
                    "invalid terminal AI job state"
            );
        }
    }

    private static void requireState(boolean valid, String message) {
        if (!valid) {
            throw new IllegalArgumentException(message);
        }
    }
}
