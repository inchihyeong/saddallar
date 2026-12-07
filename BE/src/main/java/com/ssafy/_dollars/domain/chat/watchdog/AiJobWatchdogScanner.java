package com.ssafy._dollars.domain.chat.watchdog;

import java.time.Clock;
import java.time.LocalDateTime;
import java.util.List;

import com.ssafy._dollars.domain.chat.entity.AiJobStatus;
import com.ssafy._dollars.domain.chat.notification.AiChatNotificationPublisher;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;

import org.springframework.data.domain.PageRequest;
import org.springframework.stereotype.Service;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Service
@RequiredArgsConstructor
public class AiJobWatchdogScanner {

    private final AiJobRepository aiJobRepository;
    private final AiJobTimeoutService timeoutService;
    private final AiJobWatchdogProperties properties;
    private final AiChatNotificationPublisher notificationPublisher;
    private final Clock clock;

    public void scan() {
        LocalDateTime scanTime = LocalDateTime.now(clock);
        List<ExpiredAiJobCandidate> candidates = aiJobRepository.findExpiredActiveCandidates(
                List.of(AiJobStatus.REQUESTED, AiJobStatus.PROCESSING),
                scanTime,
                PageRequest.of(0, properties.batchSize())
        );

        for (ExpiredAiJobCandidate candidate : candidates) {
            processOne(candidate);
        }
    }

    private void processOne(ExpiredAiJobCandidate candidate) {
        try {
            AiJobTimeoutOutcome outcome = timeoutService.timeout(
                    candidate.getChatId(),
                    candidate.getAiJobId()
            );
            logOutcome(candidate, outcome);
            if (outcome.notification() != null) {
                try {
                    notificationPublisher.publish(outcome.notification());
                } catch (RuntimeException exception) {
                    log.atWarn()
                            .addKeyValue("event", "ai_job_timeout_notification_failed")
                            .addKeyValue("aiJobId", candidate.getAiJobId())
                            .addKeyValue("chatId", candidate.getChatId())
                            .addKeyValue("eventId", outcome.notification().eventId())
                            .log("AI job timeout notification failed after commit", exception);
                }
            }
        } catch (RuntimeException exception) {
            log.atError()
                    .addKeyValue("event", "ai_job_timeout_processing_failed")
                    .addKeyValue("aiJobId", candidate.getAiJobId())
                    .addKeyValue("chatId", candidate.getChatId())
                    .log("AI job timeout processing failed", exception);
        }
    }

    private void logOutcome(ExpiredAiJobCandidate candidate, AiJobTimeoutOutcome outcome) {
        String event = switch (outcome.result()) {
            case TIMED_OUT -> "ai_job_timed_out";
            case SKIPPED_TERMINAL -> "ai_job_timeout_skipped_terminal";
            case SKIPPED_NOT_EXPIRED -> "ai_job_timeout_skipped_not_expired";
            case SKIPPED_MISSING -> "ai_job_timeout_skipped_missing";
        };
        if (outcome.result() == AiJobTimeoutResult.TIMED_OUT
                || outcome.result() == AiJobTimeoutResult.SKIPPED_TERMINAL) {
            log.atInfo()
                    .addKeyValue("event", event)
                    .addKeyValue("aiJobId", candidate.getAiJobId())
                    .addKeyValue("chatId", candidate.getChatId())
                    .log("AI job watchdog processed candidate");
        } else {
            log.atDebug()
                    .addKeyValue("event", event)
                    .addKeyValue("aiJobId", candidate.getAiJobId())
                    .addKeyValue("chatId", candidate.getChatId())
                    .log("AI job watchdog skipped candidate");
        }
    }
}
