package com.ssafy._dollars.domain.chat.entity;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;
import static org.assertj.core.api.Assertions.assertThatIllegalStateException;

import java.time.LocalDateTime;
import java.util.UUID;

import com.ssafy._dollars.domain.chat.constant.AiJobTerminalCodes;

import org.junit.jupiter.api.Test;

class AiJobTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 12, 0);

    @Test
    void allowsTheSupportedLifecycleTransitions() {
        AiJob job = AiJob.requested(10L, 20L, UUID.randomUUID(), NOW.plusMinutes(5), NOW);

        job.markProcessing(NOW.plusSeconds(1));
        assertThat(job.getStatus()).isEqualTo(AiJobStatus.PROCESSING);

        job.complete(30L, NOW.plusSeconds(2));
        assertThat(job.getStatus()).isEqualTo(AiJobStatus.COMPLETED);
        assertThat(job.getAssistantMessageId()).isEqualTo(30L);
        assertThat(job.getTerminalCode()).isNull();
    }

    @Test
    void rejectsTransitionsFromTerminalState() {
        AiJob job = AiJob.requested(10L, 20L, UUID.randomUUID(), NOW.plusMinutes(5), NOW);
        job.fail(AiJobTerminalCodes.AI_JOB_TIMEOUT, NOW.plusMinutes(1));

        assertThatIllegalStateException()
                .isThrownBy(() -> job.markProcessing(NOW.plusMinutes(2)));
        assertThatIllegalStateException()
                .isThrownBy(() -> job.cancel(AiJobTerminalCodes.USER_CANCELLED, NOW.plusMinutes(2)));
    }

    @Test
    void requiresTerminalFieldsForFailure() {
        assertThatIllegalArgumentException()
                .isThrownBy(() -> AiJob.builder()
                        .chatId(10L)
                        .userMessageId(20L)
                        .requestEventId(UUID.randomUUID())
                        .status(AiJobStatus.FAILED)
                        .deadlineAt(NOW.plusMinutes(5))
                        .lastActivityAt(NOW)
                        .build());
    }

    @Test
    void allowsRequestedAndProcessingCancellation() {
        AiJob requested = AiJob.requested(
                10L, 20L, UUID.randomUUID(), NOW.plusMinutes(5), NOW);

        requested.cancel(AiJobTerminalCodes.USER_CANCELLED, NOW.plusSeconds(1));

        assertThat(requested.getStatus()).isEqualTo(AiJobStatus.CANCELLED);
        assertThat(requested.getTerminalCode()).isEqualTo(AiJobTerminalCodes.USER_CANCELLED);
        assertThat(requested.getFinishedAt()).isEqualTo(NOW.plusSeconds(1));
        assertThat(requested.getLastActivityAt()).isEqualTo(NOW.plusSeconds(1));

        AiJob processing = AiJob.requested(
                10L, 21L, UUID.randomUUID(), NOW.plusMinutes(5), NOW);
        processing.markProcessing(NOW.plusSeconds(1));
        processing.cancel(AiJobTerminalCodes.USER_CANCELLED, NOW.plusSeconds(2));

        assertThat(processing.getStatus()).isEqualTo(AiJobStatus.CANCELLED);
        assertThat(processing.getTerminalCode()).isEqualTo(AiJobTerminalCodes.USER_CANCELLED);
    }

    @Test
    void rejectsCancellationFromEveryTerminalState() {
        AiJob completed = AiJob.requested(
                10L, 20L, UUID.randomUUID(), NOW.plusMinutes(5), NOW);
        completed.markProcessing(NOW.plusSeconds(1));
        completed.complete(30L, NOW.plusSeconds(2));

        AiJob failed = AiJob.requested(
                10L, 21L, UUID.randomUUID(), NOW.plusMinutes(5), NOW);
        failed.fail(AiJobTerminalCodes.AI_JOB_TIMEOUT, NOW.plusSeconds(1));

        AiJob cancelled = AiJob.requested(
                10L, 22L, UUID.randomUUID(), NOW.plusMinutes(5), NOW);
        cancelled.cancel(AiJobTerminalCodes.USER_CANCELLED, NOW.plusSeconds(1));

        assertThatIllegalStateException()
                .isThrownBy(() -> completed.cancel(AiJobTerminalCodes.USER_CANCELLED, NOW.plusSeconds(3)));
        assertThatIllegalStateException()
                .isThrownBy(() -> failed.cancel(AiJobTerminalCodes.USER_CANCELLED, NOW.plusSeconds(3)));
        assertThatIllegalStateException()
                .isThrownBy(() -> cancelled.cancel(AiJobTerminalCodes.USER_CANCELLED, NOW.plusSeconds(3)));
    }
}
