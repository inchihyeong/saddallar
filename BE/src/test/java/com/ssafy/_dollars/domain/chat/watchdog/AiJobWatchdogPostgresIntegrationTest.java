package com.ssafy._dollars.domain.chat.watchdog;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doThrow;

import java.time.Clock;
import java.time.LocalDateTime;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import com.ssafy._dollars.domain.chat.ai.event.AiChatEventEnvelope;
import com.ssafy._dollars.domain.chat.ai.event.AiChatEventParser;
import com.ssafy._dollars.domain.chat.ai.event.AiChatEventProcessor;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.entity.AiJobStatus;
import com.ssafy._dollars.domain.chat.notification.AiChatNotificationPublisher;
import com.ssafy._dollars.domain.chat.repository.AiJobEventRepository;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;

@SpringBootTest
@ActiveProfiles("postgres-smoke")
@EnabledIfEnvironmentVariable(named = "TEST_POSTGRES_URL", matches = ".+")
class AiJobWatchdogPostgresIntegrationTest {

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private AiJobTimeoutService timeoutService;

    @Autowired
    private AiChatEventProcessor processor;

    @Autowired
    private AiChatEventParser parser;

    @Autowired
    private AiJobRepository aiJobRepository;

    @Autowired
    private AiJobEventRepository aiJobEventRepository;

    @Autowired
    private Clock clock;

    private Long userId;
    private Long chatId;
    private Long jobId;
    private Long userMessageId;

    @BeforeEach
    void setUp() {
        LocalDateTime now = LocalDateTime.now(clock).withNano(0);
        String providerUserId = "watchdog-test-" + UUID.randomUUID();
        userId = jdbcTemplate.queryForObject(
                "insert into users(provider, provider_user_id, user_name, role, created_at, updated_at) "
                        + "values ('GOOGLE', ?, 'watchdog user', 'USER', ?, ?) returning user_id",
                Long.class, providerUserId, now.minusMinutes(10), now.minusMinutes(10));
        chatId = jdbcTemplate.queryForObject(
                "insert into chats(user_id, chat_title, created_at, updated_at, is_deleted) "
                        + "values (?, 'watchdog chat', ?, ?, false) returning chat_id",
                Long.class, userId, now.minusMinutes(10), now.minusMinutes(10));
        userMessageId = jdbcTemplate.queryForObject(
                "insert into messages(chat_id, role, content, created_at, updated_at, is_deleted) "
                        + "values (?, 'USER', 'watchdog question', ?, ?, false) returning message_id",
                Long.class, chatId, now.minusMinutes(9), now.minusMinutes(9));
        jobId = jdbcTemplate.queryForObject(
                "insert into ai_jobs(chat_id, user_message_id, request_event_id, status, deadline_at, "
                        + "last_activity_at, created_at, updated_at) "
                        + "values (?, ?, ?, 'REQUESTED', ?, ?, ?, ?) returning ai_job_id",
                Long.class, chatId, userMessageId, UUID.randomUUID(), now.minusSeconds(1),
                now.minusMinutes(8), now.minusMinutes(10), now.minusMinutes(10));
    }

    @AfterEach
    void tearDown() {
        if (userId != null) {
            jdbcTemplate.update("delete from users where user_id = ?", userId);
        }
    }

    @Test
    void expiresRequestedJobAndPersistsTimeoutEventAtomically() {
        AiJobTimeoutOutcome outcome = timeoutService.timeout(chatId, jobId);

        assertThat(outcome.result()).isEqualTo(AiJobTimeoutResult.TIMED_OUT);
        assertThat(jdbcTemplate.queryForObject(
                "select status from ai_jobs where ai_job_id = ?", String.class, jobId))
                .isEqualTo(AiJobStatus.FAILED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select terminal_code from ai_jobs where ai_job_id = ?", String.class, jobId))
                .isEqualTo("AI_JOB_TIMEOUT");
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from ai_job_events where ai_job_id = ? and event_type = 'AI_JOB_TIMED_OUT'",
                Long.class, jobId)).isEqualTo(1L);
    }

    @Test
    void concurrentWatchdogsProduceOneTimeoutTransitionAndOneEvent() throws Exception {
        ExecutorService executor = Executors.newFixedThreadPool(2);
        CountDownLatch ready = new CountDownLatch(2);
        CountDownLatch start = new CountDownLatch(1);
        try {
            Future<AiJobTimeoutResult> first = executor.submit(() -> timeoutConcurrently(ready, start));
            Future<AiJobTimeoutResult> second = executor.submit(() -> timeoutConcurrently(ready, start));
            assertThat(ready.await(10, TimeUnit.SECONDS)).isTrue();
            start.countDown();

            assertThat(List.of(first.get(20, TimeUnit.SECONDS), second.get(20, TimeUnit.SECONDS)))
                    .containsExactlyInAnyOrder(
                            AiJobTimeoutResult.TIMED_OUT,
                            AiJobTimeoutResult.SKIPPED_TERMINAL
                    );
        } finally {
            executor.shutdownNow();
        }

        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from ai_job_events where ai_job_id = ? and event_type = 'AI_JOB_TIMED_OUT'",
                Long.class, jobId)).isEqualTo(1L);
    }

    @Test
    void completionWinsWhenItCommitsBeforeWatchdog() {
        processor.process(completionEvent());

        AiJobTimeoutOutcome outcome = timeoutService.timeout(chatId, jobId);

        assertThat(outcome.result()).isEqualTo(AiJobTimeoutResult.SKIPPED_TERMINAL);
        assertThat(aiJobRepository.findById(jobId).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.COMPLETED);
        assertThat(aiJobEventRepository.findAll().stream()
                .filter(event -> event.getAiJobId().equals(jobId)))
                .hasSize(1);
    }

    @Test
    void timeoutWinsAndLateCompletionCannotCreateAssistantMessage() {
        timeoutService.timeout(chatId, jobId);
        processor.process(completionEvent());

        assertThat(aiJobRepository.findById(jobId).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.FAILED);
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from messages where chat_id = ? and role = 'ASSISTANT'",
                Long.class, chatId)).isZero();
        assertThat(aiJobEventRepository.findAll().stream()
                .filter(event -> event.getAiJobId().equals(jobId)))
                .hasSize(2);
    }

    @Test
    void redisNotificationFailureDoesNotRollbackCommittedTimeout() {
        AiChatNotificationPublisher publisher = org.mockito.Mockito.mock(
                AiChatNotificationPublisher.class);
        doThrow(new IllegalStateException("redis unavailable"))
                .when(publisher).publish(any());
        AiJobWatchdogScanner scanner = new AiJobWatchdogScanner(
                aiJobRepository,
                timeoutService,
                new AiJobWatchdogProperties(false, 5000, 50),
                publisher,
                clock
        );

        scanner.scan();

        assertThat(jdbcTemplate.queryForObject(
                "select status from ai_jobs where ai_job_id = ?", String.class, jobId))
                .isEqualTo(AiJobStatus.FAILED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from ai_job_events where ai_job_id = ? and event_type = 'AI_JOB_TIMED_OUT'",
                Long.class, jobId)).isEqualTo(1L);
    }

    private AiJobTimeoutResult timeoutConcurrently(
            CountDownLatch ready,
            CountDownLatch start
    ) throws InterruptedException {
        ready.countDown();
        start.await(10, TimeUnit.SECONDS);
        return timeoutService.timeout(chatId, jobId).result();
    }

    private AiChatEventEnvelope completionEvent() {
        UUID eventId = UUID.randomUUID();
        String value = "{"
                + "\"eventId\":\"" + eventId + "\"," 
                + "\"eventType\":\"" + AiEventTypes.AI_JOB_COMPLETED + "\"," 
                + "\"eventVersion\":1," 
                + "\"occurredAt\":\"2026-09-18T12:00:00Z\"," 
                + "\"producer\":\"ai-agent\"," 
                + "\"chatId\":" + chatId + "," 
                + "\"aiJobId\":" + jobId + "," 
                + "\"executionId\":\"" + UUID.randomUUID() + "\"," 
                + "\"sequenceNo\":1," 
                + "\"payload\":{\"finalAnswer\":\"late answer\"}}";
        return parser.parse(String.valueOf(chatId), value);
    }
}
