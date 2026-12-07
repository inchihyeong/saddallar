package com.ssafy._dollars.domain.chat.cancellation;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Clock;
import java.time.LocalDateTime;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import com.ssafy._dollars.domain.chat.entity.AiJobStatus;
import com.ssafy._dollars.domain.chat.watchdog.AiJobTimeoutResult;
import com.ssafy._dollars.domain.chat.watchdog.AiJobTimeoutService;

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
class AiJobCancellationPostgresIntegrationTest {

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private AiJobCancellationService cancellationService;

    @Autowired
    private AiJobTimeoutService timeoutService;

    @Autowired
    private Clock clock;

    private Long userId;
    private Long chatId;
    private Long userMessageId;
    private Long jobId;

    @BeforeEach
    void setUp() {
        LocalDateTime now = LocalDateTime.now(clock).withNano(0);
        String providerUserId = "cancel-test-" + UUID.randomUUID();
        userId = jdbcTemplate.queryForObject(
                "insert into users(provider, provider_user_id, user_name, role, created_at, updated_at) "
                        + "values ('GOOGLE', ?, 'cancel user', 'USER', ?, ?) returning user_id",
                Long.class, providerUserId, now.minusMinutes(10), now.minusMinutes(10));
        chatId = jdbcTemplate.queryForObject(
                "insert into chats(user_id, chat_title, created_at, updated_at, is_deleted) "
                        + "values (?, 'cancel chat', ?, ?, false) returning chat_id",
                Long.class, userId, now.minusMinutes(10), now.minusMinutes(10));
        userMessageId = jdbcTemplate.queryForObject(
                "insert into messages(chat_id, role, content, created_at, updated_at, is_deleted) "
                        + "values (?, 'USER', 'cancel question', ?, ?, false) returning message_id",
                Long.class, chatId, now.minusMinutes(9), now.minusMinutes(9));
        jobId = jdbcTemplate.queryForObject(
                "insert into ai_jobs(chat_id, user_message_id, request_event_id, status, deadline_at, "
                        + "started_at, last_activity_at, created_at, updated_at) "
                        + "values (?, ?, ?, 'PROCESSING', ?, ?, ?, ?, ?) returning ai_job_id",
                Long.class, chatId, userMessageId, UUID.randomUUID(), now.plusMinutes(4),
                now.minusMinutes(1), now.minusMinutes(1), now.minusMinutes(10), now.minusMinutes(10));
    }

    @AfterEach
    void tearDown() {
        if (userId != null) {
            jdbcTemplate.update("delete from users where user_id = ?", userId);
        }
    }

    @Test
    void simultaneousCancelProducesOneTransitionAndOneEvent() throws Exception {
        ExecutorService executor = Executors.newFixedThreadPool(2);
        CountDownLatch ready = new CountDownLatch(2);
        CountDownLatch start = new CountDownLatch(1);
        try {
            Future<AiJobCancellationResult> first = executor.submit(
                    () -> cancelConcurrently(ready, start));
            Future<AiJobCancellationResult> second = executor.submit(
                    () -> cancelConcurrently(ready, start));
            assertThat(ready.await(10, TimeUnit.SECONDS)).isTrue();
            start.countDown();

            assertThat(List.of(
                    first.get(20, TimeUnit.SECONDS),
                    second.get(20, TimeUnit.SECONDS)
            )).containsExactlyInAnyOrder(
                    AiJobCancellationResult.CANCELLED,
                    AiJobCancellationResult.ALREADY_TERMINAL
            );
        } finally {
            executor.shutdownNow();
        }

        assertThat(jdbcTemplate.queryForObject(
                "select status from ai_jobs where ai_job_id = ?", String.class, jobId))
                .isEqualTo(AiJobStatus.CANCELLED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select terminal_code from ai_jobs where ai_job_id = ?", String.class, jobId))
                .isEqualTo("USER_CANCELLED");
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from ai_job_events where ai_job_id = ? and event_type = 'AI_JOB_CANCELLED'",
                Long.class, jobId)).isEqualTo(1L);
    }

    @Test
    void cancelWinsOverTimeout() {
        AiJobCancellationOutcome cancellation =
                cancellationService.cancelByUser(userId, chatId, userMessageId);

        assertThat(cancellation.result()).isEqualTo(AiJobCancellationResult.CANCELLED);
        assertThat(timeoutService.timeout(chatId, jobId).result())
                .isEqualTo(AiJobTimeoutResult.SKIPPED_TERMINAL);
        assertThat(jdbcTemplate.queryForObject(
                "select status from ai_jobs where ai_job_id = ?", String.class, jobId))
                .isEqualTo(AiJobStatus.CANCELLED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from ai_job_events where ai_job_id = ?", Long.class, jobId))
                .isEqualTo(1L);
    }

    @Test
    void timeoutWinsOverCancel() {
        jdbcTemplate.update(
                "update ai_jobs set deadline_at = ? where ai_job_id = ?",
                LocalDateTime.now(clock).minusSeconds(1), jobId);

        assertThat(timeoutService.timeout(chatId, jobId).result())
                .isEqualTo(AiJobTimeoutResult.TIMED_OUT);
        assertThat(cancellationService.cancelByUser(userId, chatId, userMessageId).result())
                .isEqualTo(AiJobCancellationResult.ALREADY_TERMINAL);
        assertThat(jdbcTemplate.queryForObject(
                "select status from ai_jobs where ai_job_id = ?", String.class, jobId))
                .isEqualTo(AiJobStatus.FAILED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select terminal_code from ai_jobs where ai_job_id = ?", String.class, jobId))
                .isEqualTo("AI_JOB_TIMEOUT");
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from ai_job_events where ai_job_id = ? and event_type = 'AI_JOB_CANCELLED'",
                Long.class, jobId)).isZero();
    }

    private AiJobCancellationResult cancelConcurrently(
            CountDownLatch ready,
            CountDownLatch start
    ) throws InterruptedException {
        ready.countDown();
        start.await(10, TimeUnit.SECONDS);
        return cancellationService.cancelByUser(userId, chatId, userMessageId).result();
    }
}
