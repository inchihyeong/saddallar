package com.ssafy._dollars.domain.chat.watchdog;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.doThrow;
import static org.mockito.BDDMockito.given;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;

import com.ssafy._dollars.domain.chat.entity.AiJobStatus;
import com.ssafy._dollars.domain.chat.notification.AiChatNotification;
import com.ssafy._dollars.domain.chat.notification.AiChatNotificationPublisher;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;

@ExtendWith(MockitoExtension.class)
class AiJobWatchdogScannerTest {

    @Mock
    private AiJobRepository aiJobRepository;

    @Mock
    private AiJobTimeoutService timeoutService;

    @Mock
    private AiChatNotificationPublisher notificationPublisher;

    @Mock
    private ExpiredAiJobCandidate candidate;

    @Test
    void scansBoundedCandidatesAndPublishesOnlyAfterTimeoutOutcome() {
        AiJobWatchdogProperties properties = new AiJobWatchdogProperties(false, 5000, 50);
        AiJobWatchdogScanner scanner = new AiJobWatchdogScanner(
                aiJobRepository,
                timeoutService,
                properties,
                notificationPublisher,
                Clock.fixed(Instant.parse("2026-09-18T12:00:00Z"), ZoneOffset.UTC)
        );
        given(aiJobRepository.findExpiredActiveCandidates(any(), any(), any()))
                .willReturn(List.of(candidate));
        given(candidate.getChatId()).willReturn(10L);
        given(candidate.getAiJobId()).willReturn(20L);
        AiChatNotification notification = new AiChatNotification(
                java.util.UUID.randomUUID(), "AI_JOB_TIMED_OUT", 1L, 10L, 20L,
                null, null, "FAILED", null, null, null, "AI_JOB_TIMEOUT",
                "응답 생성 시간이 초과되었습니다.", Instant.now()
        );
        given(timeoutService.timeout(10L, 20L))
                .willReturn(new AiJobTimeoutOutcome(AiJobTimeoutResult.TIMED_OUT, notification));

        scanner.scan();

        var scanTime = ArgumentCaptor.forClass(java.time.LocalDateTime.class);
        var page = ArgumentCaptor.forClass(Pageable.class);
        verify(aiJobRepository).findExpiredActiveCandidates(
                eq(List.of(AiJobStatus.REQUESTED, AiJobStatus.PROCESSING)),
                scanTime.capture(), page.capture());
        assertThat(page.getValue()).isEqualTo(PageRequest.of(0, 50));
        verify(timeoutService).timeout(10L, 20L);
        verify(notificationPublisher).publish(notification);
    }

    @Test
    void doesNotPublishWhenCandidateWasSkipped() {
        AiJobWatchdogProperties properties = new AiJobWatchdogProperties(false, 5000, 50);
        AiJobWatchdogScanner scanner = new AiJobWatchdogScanner(
                aiJobRepository,
                timeoutService,
                properties,
                notificationPublisher,
                Clock.systemUTC()
        );
        given(aiJobRepository.findExpiredActiveCandidates(any(), any(), any()))
                .willReturn(List.of(candidate));
        given(candidate.getChatId()).willReturn(10L);
        given(candidate.getAiJobId()).willReturn(20L);
        given(timeoutService.timeout(10L, 20L))
                .willReturn(new AiJobTimeoutOutcome(AiJobTimeoutResult.SKIPPED_TERMINAL, null));

        scanner.scan();

        verify(notificationPublisher, never()).publish(any());
    }

    @Test
    void ignoresNotificationFailureAfterDatabaseTimeout() {
        AiJobWatchdogProperties properties = new AiJobWatchdogProperties(false, 5000, 50);
        AiJobWatchdogScanner scanner = new AiJobWatchdogScanner(
                aiJobRepository,
                timeoutService,
                properties,
                notificationPublisher,
                Clock.systemUTC()
        );
        given(aiJobRepository.findExpiredActiveCandidates(any(), any(), any()))
                .willReturn(List.of(candidate));
        given(candidate.getChatId()).willReturn(10L);
        given(candidate.getAiJobId()).willReturn(20L);
        AiChatNotification notification = new AiChatNotification(
                java.util.UUID.randomUUID(), "AI_JOB_TIMED_OUT", 1L, 10L, 20L,
                null, null, "FAILED", null, null, null, "AI_JOB_TIMEOUT",
                "응답 생성 시간이 초과되었습니다.", Instant.now()
        );
        given(timeoutService.timeout(10L, 20L))
                .willReturn(new AiJobTimeoutOutcome(AiJobTimeoutResult.TIMED_OUT, notification));
        doThrow(new IllegalStateException("redis unavailable"))
                .when(notificationPublisher).publish(notification);

        scanner.scan();

        verify(timeoutService).timeout(10L, 20L);
        verify(notificationPublisher).publish(notification);
    }
}
