package com.ssafy._dollars.domain.chat.cancellation;

import com.ssafy._dollars.domain.chat.notification.AiChatNotification;
import com.ssafy._dollars.domain.chat.notification.AiChatNotificationPublisher;

import org.springframework.stereotype.Service;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Service
@RequiredArgsConstructor
public class AiJobCancellationFacade {

    private final AiJobCancellationService cancellationService;
    private final AiChatNotificationPublisher notificationPublisher;

    public void cancelByUser(Long userId, Long chatId, Long userMessageId) {
        AiJobCancellationOutcome outcome = cancellationService.cancelByUser(
                userId,
                chatId,
                userMessageId
        );
        logCancellationResult(outcome, chatId, userMessageId);

        AiChatNotification notification = outcome.notification();
        if (notification == null) {
            return;
        }

        try {
            notificationPublisher.publish(notification);
        } catch (RuntimeException exception) {
            log.atWarn()
                    .addKeyValue("event", "ai_job_cancel_notification_failed")
                    .addKeyValue("eventId", notification.eventId())
                    .addKeyValue("chatId", notification.chatId())
                    .addKeyValue("aiJobId", notification.aiJobId())
                    .log("AI job cancellation notification failed after commit", exception);
        }
    }

    private void logCancellationResult(
            AiJobCancellationOutcome outcome,
            Long chatId,
            Long userMessageId
    ) {
        if (outcome.result() == AiJobCancellationResult.ALREADY_TERMINAL) {
            log.atDebug()
                    .addKeyValue("event", "ai_job_cancel_skipped_terminal")
                    .addKeyValue("chatId", chatId)
                    .addKeyValue("userMessageId", userMessageId)
                    .addKeyValue("aiJobId", outcome.aiJobId())
                    .addKeyValue("terminalCode", outcome.terminalCode())
                    .log("AI job cancellation skipped because the job is terminal");
            return;
        }

        log.atInfo()
                .addKeyValue("event", "ai_job_cancelled")
                .addKeyValue("eventId", outcome.eventId())
                .addKeyValue("chatId", chatId)
                .addKeyValue("userMessageId", userMessageId)
                .addKeyValue("aiJobId", outcome.aiJobId())
                .addKeyValue("terminalCode", outcome.terminalCode())
                .log("AI job cancelled after commit");
    }
}
