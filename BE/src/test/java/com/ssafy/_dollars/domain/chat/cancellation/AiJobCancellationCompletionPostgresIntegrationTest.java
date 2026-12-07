package com.ssafy._dollars.domain.chat.cancellation;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;

import java.time.Clock;
import java.time.LocalDateTime;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import com.ssafy._dollars.domain.chat.ai.event.AiChatEventEnvelope;
import com.ssafy._dollars.domain.chat.ai.event.AiChatEventParser;
import com.ssafy._dollars.domain.chat.ai.event.AiChatEventProcessor;
import com.ssafy._dollars.domain.chat.ai.event.AiEventProcessingOutcome;
import com.ssafy._dollars.domain.chat.ai.event.AiEventProcessingResult;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.entity.AiJobStatus;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.repository.AiJobEventRepository;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;

import jakarta.persistence.EntityManager;
import jakarta.persistence.LockModeType;

@SpringBootTest
@ActiveProfiles("postgres-smoke")
@EnabledIfEnvironmentVariable(named = "TEST_POSTGRES_URL", matches = ".+")
class AiJobCancellationCompletionPostgresIntegrationTest {

    private static final String USER_NAME = "cancel-completion-test";

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private Clock clock;

    @Autowired
    private AiJobCancellationService cancellationService;

    @Autowired
    private AiChatEventProcessor eventProcessor;

    @Autowired
    private AiChatEventParser eventParser;

    @Autowired
    private EntityManager entityManager;

    @Autowired
    private AiJobRepository aiJobRepository;

    @Autowired
    private AiJobEventRepository aiJobEventRepository;

    @MockitoSpyBean
    private AiJobCancellationExecutor cancellationExecutor;

    @MockitoSpyBean
    private ChatRepository chatRepository;

    @MockitoSpyBean
    private MessageRepository messageRepository;

    private Long userId;
    private Long chatId;
    private Long userMessageId;
    private Long aiJobId;
    private LocalDateTime now;

    @BeforeEach
    void setUp() {
        now = LocalDateTime.now(clock).withNano(0);
        String providerUserId = USER_NAME + "-" + UUID.randomUUID();
        userId = jdbcTemplate.queryForObject(
                "insert into users(provider, provider_user_id, user_name, role, created_at, updated_at) "
                        + "values ('GOOGLE', ?, 'cancel completion user', 'USER', ?, ?) returning user_id",
                Long.class, providerUserId, now.minusMinutes(10), now.minusMinutes(10));
        chatId = jdbcTemplate.queryForObject(
                "insert into chats(user_id, chat_title, created_at, updated_at, is_deleted) "
                        + "values (?, 'cancel completion chat', ?, ?, false) returning chat_id",
                Long.class, userId, now.minusMinutes(10), now.minusMinutes(10));
        userMessageId = jdbcTemplate.queryForObject(
                "insert into messages(chat_id, role, content, created_at, updated_at, is_deleted) "
                        + "values (?, 'USER', 'cancel completion question', ?, ?, false) returning message_id",
                Long.class, chatId, now.minusMinutes(9), now.minusMinutes(9));
        aiJobId = jdbcTemplate.queryForObject(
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
    void cancelFirstWinsAndCompletionIsRecordedAsLate() throws Exception {
        CountDownLatch cancelMutationReached = new CountDownLatch(1);
        CountDownLatch releaseCancel = new CountDownLatch(1);
        CountDownLatch completionLockAttempted = new CountDownLatch(1);

        doAnswer(invocation -> {
            AiJobCancellationOutcome outcome = (AiJobCancellationOutcome) invocation.callRealMethod();
            cancelMutationReached.countDown();
            await(releaseCancel);
            return outcome;
        }).when(cancellationExecutor).cancel(
                any(), any(), eq(AiJobCancellationReason.USER_CANCELLED));

        doAnswer(invocation -> {
            completionLockAttempted.countDown();
            Long lockedChatId = invocation.getArgument(0, Long.class);
            return entityManager.createQuery(
                            "select c from Chat c where c.id = :chatId", Chat.class)
                    .setParameter("chatId", lockedChatId)
                    .setLockMode(LockModeType.PESSIMISTIC_WRITE)
                    .getResultStream()
                    .findFirst();
        }).when(chatRepository).findByIdForUpdate(eq(chatId));

        ExecutorService executor = Executors.newFixedThreadPool(2);
        try {
            Future<AiJobCancellationOutcome> cancel = executor.submit(
                    () -> cancellationService.cancelByUser(userId, chatId, userMessageId));
            assertThat(cancelMutationReached.await(10, TimeUnit.SECONDS)).isTrue();

            Future<AiEventProcessingOutcome> completion = executor.submit(
                    () -> eventProcessor.processOutcome(completionEvent()));
            assertThat(completionLockAttempted.await(10, TimeUnit.SECONDS)).isTrue();

            releaseCancel.countDown();

            assertThat(cancel.get(20, TimeUnit.SECONDS).result())
                    .isEqualTo(AiJobCancellationResult.CANCELLED);
            AiEventProcessingOutcome completionOutcome = completion.get(20, TimeUnit.SECONDS);
            assertThat(completionOutcome.result()).isEqualTo(AiEventProcessingResult.LATE_RECORDED);
            assertThat(completionOutcome.notification()).isNull();
        } finally {
            releaseCancel.countDown();
            executor.shutdownNow();
        }

        assertThat(aiJobRepository.findById(aiJobId).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.CANCELLED);
        assertThat(jdbcTemplate.queryForObject(
                "select terminal_code from ai_jobs where ai_job_id = ?", String.class, aiJobId))
                .isEqualTo("USER_CANCELLED");
        assertThat(assistantMessageCount()).isZero();
        assertThat(aiJobEventRepository.findAll()).extracting(event -> event.getEventType())
                .containsExactlyInAnyOrder(
                        AiEventTypes.AI_JOB_CANCELLED,
                        AiEventTypes.AI_JOB_COMPLETED
                );
    }

    @Test
    void completionFirstWinsAndCancelBecomesAlreadyTerminal() throws Exception {
        CountDownLatch completionMutationReached = new CountDownLatch(1);
        CountDownLatch releaseCompletion = new CountDownLatch(1);
        CountDownLatch cancelLockAttempted = new CountDownLatch(1);

        doAnswer(invocation -> {
            Message message = invocation.getArgument(0, Message.class);
            entityManager.persist(message);
            if (message.getRole() == MessageRole.ASSISTANT) {
                completionMutationReached.countDown();
                await(releaseCompletion);
            }
            return message;
        }).when(messageRepository).save(any(Message.class));

        doAnswer(invocation -> {
            cancelLockAttempted.countDown();
            Long lockedChatId = invocation.getArgument(0, Long.class);
            Long lockedUserId = invocation.getArgument(1, Long.class);
            return entityManager.createQuery(
                            "select c from Chat c "
                                    + "where c.id = :chatId "
                                    + "and c.userId = :userId "
                                    + "and c.deleted = false", Chat.class)
                    .setParameter("chatId", lockedChatId)
                    .setParameter("userId", lockedUserId)
                    .setLockMode(LockModeType.PESSIMISTIC_WRITE)
                    .getResultStream()
                    .findFirst();
        }).when(chatRepository).findOwnedActiveByIdForUpdate(eq(chatId), eq(userId));

        ExecutorService executor = Executors.newFixedThreadPool(2);
        try {
            Future<AiEventProcessingOutcome> completion = executor.submit(
                    () -> eventProcessor.processOutcome(completionEvent()));
            assertThat(completionMutationReached.await(10, TimeUnit.SECONDS)).isTrue();

            Future<AiJobCancellationOutcome> cancel = executor.submit(
                    () -> cancellationService.cancelByUser(userId, chatId, userMessageId));
            assertThat(cancelLockAttempted.await(10, TimeUnit.SECONDS)).isTrue();

            releaseCompletion.countDown();

            assertThat(completion.get(20, TimeUnit.SECONDS).result())
                    .isEqualTo(AiEventProcessingResult.APPLIED);
            AiJobCancellationOutcome cancelOutcome = cancel.get(20, TimeUnit.SECONDS);
            assertThat(cancelOutcome.result()).isEqualTo(AiJobCancellationResult.ALREADY_TERMINAL);
            assertThat(cancelOutcome.notification()).isNull();
        } finally {
            releaseCompletion.countDown();
            executor.shutdownNow();
        }

        assertThat(aiJobRepository.findById(aiJobId).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.COMPLETED);
        assertThat(aiJobRepository.findById(aiJobId).orElseThrow().getAssistantMessageId())
                .isNotNull();
        assertThat(assistantMessageCount()).isEqualTo(1);
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from ai_job_events where ai_job_id = ? and event_type = 'AI_JOB_CANCELLED'",
                Long.class, aiJobId)).isZero();
    }

    private AiChatEventEnvelope completionEvent() {
        UUID eventId = UUID.randomUUID();
        return eventParser.parse(String.valueOf(chatId), "{"
                + "\"eventId\":\"" + eventId + "\","
                + "\"eventType\":\"" + AiEventTypes.AI_JOB_COMPLETED + "\","
                + "\"eventVersion\":1,"
                + "\"occurredAt\":\"2026-09-18T12:00:00Z\","
                + "\"producer\":\"ai-agent\","
                + "\"chatId\":" + chatId + ","
                + "\"aiJobId\":" + aiJobId + ","
                + "\"executionId\":\"" + UUID.randomUUID() + "\","
                + "\"sequenceNo\":1,"
                + "\"payload\":{\"finalAnswer\":\"race completion\"}"
                + "}");
    }

    private int assistantMessageCount() {
        return jdbcTemplate.queryForObject(
                "select count(*) from messages where chat_id = ? and role = 'ASSISTANT'",
                Integer.class, chatId);
    }

    private static void await(CountDownLatch latch) {
        try {
            if (!latch.await(10, TimeUnit.SECONDS)) {
                throw new IllegalStateException("timed out waiting for cancellation/completion race");
            }
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("interrupted while waiting for cancellation/completion race", exception);
        }
    }
}
