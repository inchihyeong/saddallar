package com.ssafy._dollars.domain.chat.watchdog;

import java.time.Clock;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.Objects;
import java.util.UUID;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.ssafy._dollars.domain.chat.constant.AiEventProducers;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.constant.AiJobTerminalCodes;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.AiJobEvent;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.notification.AiChatNotification;
import com.ssafy._dollars.domain.chat.repository.AiJobEventRepository;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import lombok.RequiredArgsConstructor;

@Service
@RequiredArgsConstructor
public class AiJobTimeoutService {

    private static final String TIMEOUT_MESSAGE = "응답 생성 시간이 초과되었습니다.";

    private final ChatRepository chatRepository;
    private final AiJobRepository aiJobRepository;
    private final AiJobEventRepository aiJobEventRepository;
    private final Clock clock;

    @Transactional
    public AiJobTimeoutOutcome timeout(Long chatId, Long aiJobId) {
        Chat chat = chatRepository.findByIdForUpdate(chatId).orElse(null);
        if (chat == null) {
            return skippedMissing();
        }

        AiJob job = aiJobRepository.findByIdForUpdate(aiJobId).orElse(null);
        if (job == null) {
            return skippedMissing();
        }
        if (!Objects.equals(chatId, job.getChatId())) {
            throw new IllegalStateException("AI job candidate chat does not match job");
        }

        LocalDateTime now = LocalDateTime.now(clock);
        if (!job.isActive()) {
            return new AiJobTimeoutOutcome(AiJobTimeoutResult.SKIPPED_TERMINAL, null);
        }
        if (job.getDeadlineAt().isAfter(now)) {
            return new AiJobTimeoutOutcome(AiJobTimeoutResult.SKIPPED_NOT_EXPIRED, null);
        }

        job.fail(AiJobTerminalCodes.AI_JOB_TIMEOUT, now);
        UUID timeoutEventId = UUID.randomUUID();
        ObjectNode payload = JsonNodeFactory.instance.objectNode();
        payload.put("terminalCode", AiJobTerminalCodes.AI_JOB_TIMEOUT);

        aiJobEventRepository.save(AiJobEvent.builder()
                .eventId(timeoutEventId)
                .aiJobId(job.getAiJobId())
                .eventType(AiEventTypes.AI_JOB_TIMED_OUT)
                .eventVersion((short) 1)
                .producer(AiEventProducers.BACKEND)
                .payload(payload)
                .publicMessage(TIMEOUT_MESSAGE)
                .occurredAt(now)
                .recordedAt(now)
                .build());

        AiChatNotification notification = new AiChatNotification(
                timeoutEventId,
                AiEventTypes.AI_JOB_TIMED_OUT,
                chat.getUserId(),
                chat.getId(),
                job.getAiJobId(),
                null,
                null,
                job.getStatus().name(),
                null,
                null,
                null,
                AiJobTerminalCodes.AI_JOB_TIMEOUT,
                TIMEOUT_MESSAGE,
                now.toInstant(ZoneOffset.UTC)
        );
        return new AiJobTimeoutOutcome(AiJobTimeoutResult.TIMED_OUT, notification);
    }

    private AiJobTimeoutOutcome skippedMissing() {
        return new AiJobTimeoutOutcome(AiJobTimeoutResult.SKIPPED_MISSING, null);
    }
}
