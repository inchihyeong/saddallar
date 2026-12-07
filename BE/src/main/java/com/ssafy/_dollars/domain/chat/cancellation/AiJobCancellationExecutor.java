package com.ssafy._dollars.domain.chat.cancellation;

import java.time.Clock;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.UUID;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.ssafy._dollars.domain.chat.constant.AiEventProducers;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.AiJobEvent;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.notification.AiChatNotification;
import com.ssafy._dollars.domain.chat.repository.AiJobEventRepository;

import org.springframework.stereotype.Component;

import lombok.RequiredArgsConstructor;

/**
 * Applies cancellation to an already locked Chat and AiJob.
 * Callers must acquire locks in the order Chat -> AiJob.
 */
@Component
@RequiredArgsConstructor
public class AiJobCancellationExecutor {

    private final AiJobEventRepository aiJobEventRepository;
    private final Clock clock;

    public AiJobCancellationOutcome cancel(
            Chat chat,
            AiJob job,
            AiJobCancellationReason reason
    ) {
        if (!job.isActive()) {
            return new AiJobCancellationOutcome(
                    AiJobCancellationResult.ALREADY_TERMINAL,
                    null,
                    null,
                    job.getAiJobId(),
                    job.getTerminalCode()
            );
        }

        LocalDateTime now = LocalDateTime.now(clock);
        UUID eventId = UUID.randomUUID();
        ObjectNode payload = JsonNodeFactory.instance.objectNode();
        payload.put("terminalCode", reason.terminalCode());

        job.cancel(reason.terminalCode(), now);
        aiJobEventRepository.save(AiJobEvent.builder()
                .eventId(eventId)
                .aiJobId(job.getAiJobId())
                .eventType(AiEventTypes.AI_JOB_CANCELLED)
                .eventVersion((short) 1)
                .producer(AiEventProducers.BACKEND)
                .payload(payload)
                .publicMessage(reason.publicMessage())
                .occurredAt(now)
                .recordedAt(now)
                .build());

        AiChatNotification notification = reason == AiJobCancellationReason.USER_CANCELLED
                ? new AiChatNotification(
                        eventId,
                        AiEventTypes.AI_JOB_CANCELLED,
                        chat.getUserId(),
                        chat.getId(),
                        job.getAiJobId(),
                        null,
                        null,
                        job.getStatus().name(),
                        null,
                        null,
                        null,
                        reason.terminalCode(),
                        reason.publicMessage(),
                        now.toInstant(ZoneOffset.UTC)
                )
                : null;

        return new AiJobCancellationOutcome(
                AiJobCancellationResult.CANCELLED,
                notification,
                eventId,
                job.getAiJobId(),
                reason.terminalCode()
        );
    }
}
