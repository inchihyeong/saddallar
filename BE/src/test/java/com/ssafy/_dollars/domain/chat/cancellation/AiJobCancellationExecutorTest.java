package com.ssafy._dollars.domain.chat.cancellation;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.UUID;

import com.ssafy._dollars.domain.chat.constant.AiEventProducers;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.AiJobEvent;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.repository.AiJobEventRepository;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

@ExtendWith(MockitoExtension.class)
class AiJobCancellationExecutorTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 12, 0);

    @Mock
    private AiJobEventRepository eventRepository;

    private AiJobCancellationExecutor executor;
    private Chat chat;

    @BeforeEach
    void setUp() {
        executor = new AiJobCancellationExecutor(
                eventRepository,
                Clock.fixed(Instant.parse("2026-09-18T12:00:00Z"), ZoneOffset.UTC)
        );
        chat = Chat.builder().userId(42L).title("chat").build();
        ReflectionTestUtils.setField(chat, "id", 10L);
    }

    @Test
    void cancelsActiveJobAndCreatesUserCancellationNotification() {
        AiJob job = AiJob.requested(
                10L, 20L, UUID.randomUUID(), NOW.plusMinutes(5), NOW);
        ReflectionTestUtils.setField(job, "aiJobId", 30L);

        AiJobCancellationOutcome outcome = executor.cancel(
                chat, job, AiJobCancellationReason.USER_CANCELLED);

        assertThat(outcome.result()).isEqualTo(AiJobCancellationResult.CANCELLED);
        assertThat(job.getStatus()).isEqualTo(com.ssafy._dollars.domain.chat.entity.AiJobStatus.CANCELLED);
        assertThat(job.getTerminalCode()).isEqualTo("USER_CANCELLED");
        assertThat(outcome.notification()).isNotNull();
        assertThat(outcome.notification().eventType()).isEqualTo(AiEventTypes.AI_JOB_CANCELLED);
        assertThat(outcome.notification().terminalCode()).isEqualTo("USER_CANCELLED");
        assertThat(outcome.notification().executionId()).isNull();
        assertThat(outcome.notification().sequenceNo()).isNull();

        ArgumentCaptor<AiJobEvent> captor = ArgumentCaptor.forClass(AiJobEvent.class);
        verify(eventRepository).save(captor.capture());
        AiJobEvent event = captor.getValue();
        assertThat(event.getEventType()).isEqualTo(AiEventTypes.AI_JOB_CANCELLED);
        assertThat(event.getProducer()).isEqualTo(AiEventProducers.BACKEND);
        assertThat(event.getExecutionId()).isNull();
        assertThat(event.getSequenceNo()).isNull();
        assertThat(event.getPayload().get("terminalCode").asText())
                .isEqualTo("USER_CANCELLED");
    }

    @Test
    void chatDeletionCancellationCreatesEventWithoutNotification() {
        AiJob job = AiJob.requested(
                10L, 20L, UUID.randomUUID(), NOW.plusMinutes(5), NOW);
        ReflectionTestUtils.setField(job, "aiJobId", 30L);

        AiJobCancellationOutcome outcome = executor.cancel(
                chat, job, AiJobCancellationReason.CHAT_DELETED);

        assertThat(outcome.result()).isEqualTo(AiJobCancellationResult.CANCELLED);
        assertThat(outcome.notification()).isNull();
        assertThat(job.getTerminalCode()).isEqualTo("CHAT_DELETED");
        verify(eventRepository).save(any(AiJobEvent.class));
    }

    @Test
    void terminalJobIsIdempotentWithoutEventOrNotification() {
        AiJob job = AiJob.requested(
                10L, 20L, UUID.randomUUID(), NOW.plusMinutes(5), NOW);
        job.fail("AI_JOB_TIMEOUT", NOW.plusSeconds(1));

        AiJobCancellationOutcome outcome = executor.cancel(
                chat, job, AiJobCancellationReason.USER_CANCELLED);

        assertThat(outcome.result()).isEqualTo(AiJobCancellationResult.ALREADY_TERMINAL);
        assertThat(outcome.notification()).isNull();
        verify(eventRepository, never()).save(any());
    }
}
