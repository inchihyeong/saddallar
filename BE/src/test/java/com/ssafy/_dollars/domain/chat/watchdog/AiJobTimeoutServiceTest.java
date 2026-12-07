package com.ssafy._dollars.domain.chat.watchdog;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.Optional;

import com.ssafy._dollars.domain.chat.constant.AiEventProducers;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.constant.AiJobTerminalCodes;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.AiJobEvent;
import com.ssafy._dollars.domain.chat.entity.AiJobStatus;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.repository.AiJobEventRepository;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

@ExtendWith(MockitoExtension.class)
class AiJobTimeoutServiceTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 12, 0);
    private static final Long CHAT_ID = 10L;
    private static final Long JOB_ID = 20L;

    @Mock
    private ChatRepository chatRepository;

    @Mock
    private AiJobRepository aiJobRepository;

    @Mock
    private AiJobEventRepository aiJobEventRepository;

    private AiJobTimeoutService service;
    private Chat chat;

    @BeforeEach
    void setUp() {
        service = new AiJobTimeoutService(
                chatRepository,
                aiJobRepository,
                aiJobEventRepository,
                Clock.fixed(Instant.parse("2026-09-18T12:00:00Z"), ZoneOffset.UTC)
        );
        chat = Chat.builder().userId(99L).title("chat").build();
        ReflectionTestUtils.setField(chat, "id", CHAT_ID);
        given(chatRepository.findByIdForUpdate(CHAT_ID)).willReturn(Optional.of(chat));
    }

    @Test
    void timesOutExpiredRequestedJobAndCreatesBackendTimeoutEvent() {
        AiJob job = expiredRequestedJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));

        AiJobTimeoutOutcome outcome = service.timeout(CHAT_ID, JOB_ID);

        assertThat(outcome.result()).isEqualTo(AiJobTimeoutResult.TIMED_OUT);
        assertThat(outcome.notification().eventType()).isEqualTo(AiEventTypes.AI_JOB_TIMED_OUT);
        assertThat(outcome.notification().userId()).isEqualTo(99L);
        assertThat(outcome.notification().executionId()).isNull();
        assertThat(outcome.notification().sequenceNo()).isNull();
        assertThat(outcome.notification().jobStatus()).isEqualTo("FAILED");
        assertThat(job.getStatus()).isEqualTo(AiJobStatus.FAILED);
        assertThat(job.getTerminalCode()).isEqualTo(AiJobTerminalCodes.AI_JOB_TIMEOUT);

        ArgumentCaptor<AiJobEvent> captor = ArgumentCaptor.forClass(AiJobEvent.class);
        verify(aiJobEventRepository).save(captor.capture());
        AiJobEvent event = captor.getValue();
        assertThat(event.getEventType()).isEqualTo(AiEventTypes.AI_JOB_TIMED_OUT);
        assertThat(event.getProducer()).isEqualTo(AiEventProducers.BACKEND);
        assertThat(event.getExecutionId()).isNull();
        assertThat(event.getSequenceNo()).isNull();
        assertThat(event.getPayload().get("terminalCode").asText())
                .isEqualTo(AiJobTerminalCodes.AI_JOB_TIMEOUT);
    }

    @Test
    void timesOutExpiredProcessingJob() {
        AiJob job = expiredProcessingJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));

        AiJobTimeoutOutcome outcome = service.timeout(CHAT_ID, JOB_ID);

        assertThat(outcome.result()).isEqualTo(AiJobTimeoutResult.TIMED_OUT);
        assertThat(job.getStatus()).isEqualTo(AiJobStatus.FAILED);
    }

    @Test
    void skipsNotExpiredJobAfterLockRecheck() {
        AiJob job = AiJob.requested(CHAT_ID, 30L, java.util.UUID.randomUUID(), NOW.plusMinutes(1), NOW.minusMinutes(1));
        ReflectionTestUtils.setField(job, "aiJobId", JOB_ID);
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));

        AiJobTimeoutOutcome outcome = service.timeout(CHAT_ID, JOB_ID);

        assertThat(outcome.result()).isEqualTo(AiJobTimeoutResult.SKIPPED_NOT_EXPIRED);
        verify(aiJobEventRepository, never()).save(any());
        assertThat(job.getStatus()).isEqualTo(AiJobStatus.REQUESTED);
    }

    @Test
    void skipsEveryTerminalStateWithoutOverwritingTerminalCode() {
        for (AiJobStatus terminalStatus : new AiJobStatus[] {
                AiJobStatus.COMPLETED, AiJobStatus.FAILED, AiJobStatus.CANCELLED
        }) {
            AiJob job = expiredRequestedJob();
            if (terminalStatus == AiJobStatus.COMPLETED) {
                job.markProcessing(NOW.minusMinutes(1));
                job.complete(77L, NOW.minusSeconds(1));
            } else if (terminalStatus == AiJobStatus.FAILED) {
                job.fail("ORIGINAL_FAILURE", NOW.minusSeconds(1));
            } else {
                job.cancel("USER_CANCELLED", NOW.minusSeconds(1));
            }
            given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));

            AiJobTimeoutOutcome outcome = service.timeout(CHAT_ID, JOB_ID);

            assertThat(outcome.result()).isEqualTo(AiJobTimeoutResult.SKIPPED_TERMINAL);
            verify(aiJobEventRepository, never()).save(any());
        }
    }

    private AiJob expiredRequestedJob() {
        AiJob job = AiJob.requested(
                CHAT_ID,
                30L,
                java.util.UUID.randomUUID(),
                NOW.minusSeconds(1),
                NOW.minusMinutes(1)
        );
        ReflectionTestUtils.setField(job, "aiJobId", JOB_ID);
        return job;
    }

    private AiJob expiredProcessingJob() {
        AiJob job = expiredRequestedJob();
        job.markProcessing(NOW.minusSeconds(30));
        return job;
    }
}
