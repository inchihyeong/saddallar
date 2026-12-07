package com.ssafy._dollars.domain.order.service;

import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.ssafy._dollars.domain.order.entity.OrderNotificationOutbox;
import com.ssafy._dollars.domain.order.repository.OrderNotificationOutboxRepository;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.sql.Timestamp;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import static org.assertj.core.api.Assertions.assertThat;

/** PostgreSQL-only notification outbox claim/fencing tests for a disposable smoke database. */
@SpringBootTest
@ActiveProfiles("postgres-smoke")
@EnabledIfEnvironmentVariable(named = "TEST_POSTGRES_URL", matches = ".+")
class OrderNotificationOutboxPostgresIntegrationTest {

    @Autowired private JdbcTemplate jdbc;
    @Autowired private OrderNotificationOutboxRepository outboxRepository;
    @Autowired private OrderNotificationOutboxClaimService claimService;
    @Autowired private OrderNotificationOutboxStateService stateService;
    @Autowired private Clock clock;
    @Autowired private PlatformTransactionManager transactionManager;

    private final List<Fixture> fixtures = new ArrayList<>();

    @AfterEach
    void cleanup() {
        for (Fixture fixture : fixtures) {
            jdbc.update("delete from orders where order_id = ?", fixture.orderId());
            jdbc.update("delete from order_executions where execution_id = ?", fixture.executionId());
            jdbc.update("delete from order_approvals where approval_id = ?", fixture.approvalId());
            jdbc.update("delete from messages where message_id = ?", fixture.messageId());
            jdbc.update("delete from chats where chat_id = ?", fixture.chatId());
            jdbc.update("delete from users where user_id = ?", fixture.userId());
        }
        fixtures.clear();
    }

    @Test
    void concurrentClaimsAreDisjointAndEachAttemptIncrementsOnce() throws Exception {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        List<Fixture> created = List.of(
                fixture(now), fixture(now), fixture(now), fixture(now)
        );
        CountDownLatch ready = new CountDownLatch(2);
        CountDownLatch start = new CountDownLatch(1);
        ExecutorService executor = Executors.newFixedThreadPool(2);
        try {
            Future<List<ClaimedOrderNotification>> first = executor.submit(() -> claimAfter(start, ready, now));
            Future<List<ClaimedOrderNotification>> second = executor.submit(() -> claimAfter(start, ready, now));
            ready.await();
            start.countDown();

            List<ClaimedOrderNotification> claimed = new ArrayList<>();
            claimed.addAll(first.get());
            claimed.addAll(second.get());

            assertThat(claimed).hasSize(4)
                    .extracting(ClaimedOrderNotification::outboxId)
                    .doesNotHaveDuplicates()
                    .containsExactlyInAnyOrderElementsOf(created.stream()
                            .map(Fixture::outboxId).toList());
            for (Fixture fixture : created) {
                var row = jdbc.queryForMap(
                        "select status, claim_token, locked_by, locked_until, attempt_count "
                                + "from order_notification_outbox where order_notification_outbox_id = ?",
                        fixture.outboxId());
                assertThat(row.get("status")).isEqualTo("PUBLISHING");
                assertThat(row.get("claim_token")).isNotNull();
                assertThat(row.get("locked_by")).isNotNull();
                assertThat(row.get("locked_until")).isNotNull();
                assertThat(row.get("attempt_count")).isEqualTo(1);
            }
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void skipLockedMovesToTheNextCandidateWithoutBlocking() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture locked = fixture(now);
        Fixture available = fixture(now);
        TransactionTemplate outer = new TransactionTemplate(transactionManager);

        outer.executeWithoutResult(status -> {
            jdbc.queryForObject(
                    "select order_notification_outbox_id from order_notification_outbox "
                            + "where order_notification_outbox_id = ? for update",
                    Long.class, locked.outboxId());
            List<ClaimedOrderNotification> claimed = claimService.claim(1, now);
            assertThat(claimed).hasSize(1);
            assertThat(claimed.get(0).outboxId()).isEqualTo(available.outboxId());
        });

        assertThat(jdbc.queryForObject(
                "select status from order_notification_outbox where order_notification_outbox_id = ?",
                String.class, locked.outboxId())).isEqualTo("PENDING");
    }

    @Test
    void futurePendingAndValidPublishingLeaseAreNotClaimable() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture future = fixture(now.plusSeconds(30));
        Fixture validPublishing = fixture(now);
        UUID oldToken = UUID.randomUUID();
        jdbc.update(
                "update order_notification_outbox set status = 'PUBLISHING', claim_token = ?, "
                        + "locked_by = 'old-pod', locked_until = ?, attempt_count = 1 "
                        + "where order_notification_outbox_id = ?",
                oldToken, Timestamp.from(now.plusSeconds(30)), validPublishing.outboxId());

        assertThat(claimService.claim(10, now)).isEmpty();
        assertThat(jdbc.queryForObject(
                "select claim_token from order_notification_outbox where order_notification_outbox_id = ?",
                UUID.class, validPublishing.outboxId())).isEqualTo(oldToken);
        assertThat(jdbc.queryForObject(
                "select next_attempt_at > ? from order_notification_outbox where order_notification_outbox_id = ?",
                Boolean.class, Timestamp.from(now), future.outboxId())).isTrue();
    }

    @Test
    void expiredPublishingLeaseIsRecoveredAndReclaimedWithOneAdditionalAttempt() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture(now);
        UUID oldToken = UUID.randomUUID();
        jdbc.update(
                "update order_notification_outbox set status = 'PUBLISHING', claim_token = ?, "
                        + "locked_by = 'old-pod', locked_until = ?, attempt_count = 1 "
                        + "where order_notification_outbox_id = ?",
                oldToken, Timestamp.from(now.minusSeconds(1)), fixture.outboxId());

        List<ClaimedOrderNotification> claimed = claimService.claim(1, now);

        assertThat(claimed).singleElement()
                .extracting(ClaimedOrderNotification::outboxId)
                .isEqualTo(fixture.outboxId());
        assertThat(claimed.get(0).claimToken()).isNotEqualTo(oldToken);
        assertThat(jdbc.queryForObject(
                "select status from order_notification_outbox where order_notification_outbox_id = ?",
                String.class, fixture.outboxId())).isEqualTo("PUBLISHING");
        assertThat(jdbc.queryForObject(
                "select attempt_count from order_notification_outbox where order_notification_outbox_id = ?",
                Integer.class, fixture.outboxId())).isEqualTo(2);
    }

    @Test
    void staleWorkerCannotFinalizeOrReleaseNewClaim() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture(now);
        ClaimedOrderNotification workerA = claimService.claim(1, now).get(0);
        ClaimedOrderNotification workerB = claimService.claim(1, now.plusSeconds(31)).get(0);

        assertThat(stateService.markPublished(workerA)).isFalse();
        assertThat(stateService.handleFailure(workerA, new IllegalStateException("late"))).isFalse();
        assertThat(jdbc.queryForObject(
                "select status from order_notification_outbox where order_notification_outbox_id = ?",
                String.class, fixture.outboxId())).isEqualTo("PUBLISHING");
        assertThat(jdbc.queryForObject(
                "select claim_token from order_notification_outbox where order_notification_outbox_id = ?",
                UUID.class, fixture.outboxId())).isEqualTo(workerB.claimToken());

        assertThat(stateService.markPublished(workerB)).isTrue();
        assertThat(jdbc.queryForObject(
                "select status from order_notification_outbox where order_notification_outbox_id = ?",
                String.class, fixture.outboxId())).isEqualTo("PUBLISHED");
    }

    private List<ClaimedOrderNotification> claimAfter(
            CountDownLatch start,
            CountDownLatch ready,
            Instant now
    ) throws InterruptedException {
        ready.countDown();
        start.await();
        return claimService.claim(2, now);
    }

    private Fixture fixture(Instant nextAttemptAt) {
        String suffix = UUID.randomUUID().toString();
        LocalDateTime legacyNow = LocalDateTime.ofInstant(nextAttemptAt, ZoneOffset.UTC);
        Long userId = jdbc.queryForObject(
                "insert into users(provider, provider_user_id, user_name, role, created_at, updated_at) "
                        + "values ('GOOGLE', ?, 'Outbox test user', 'USER', ?, ?) returning user_id",
                Long.class, "notification-outbox-" + suffix, legacyNow, legacyNow);
        Long chatId = jdbc.queryForObject(
                "insert into chats(user_id, chat_title, created_at, updated_at, is_deleted) "
                        + "values (?, 'Outbox test', ?, ?, false) returning chat_id",
                Long.class, userId, legacyNow, legacyNow);
        Long messageId = jdbc.queryForObject(
                "insert into messages(chat_id, role, content, created_at, updated_at, is_deleted) "
                        + "values (?, 'ASSISTANT', 'Outbox test', ?, ?, false) returning message_id",
                Long.class, chatId, legacyNow, legacyNow);
        String approvalId = "outbox-" + suffix;
        Long approvalPk = jdbc.queryForObject(
                "insert into order_approvals(approval_id, user_id, chat_id, message_id, environment, "
                        + "symbol, stock_name, side, quantity, order_type, price, estimated_amount, "
                        + "is_estimate, reference_price, is_full_sell, warnings, expires_at, status, created_at, updated_at) "
                        + "values (?, ?, ?, ?, 'DEMO', '005930', 'Test', 'BUY', 1, 'LIMIT', 100, 100, false, "
                        + "100, false, '[]', ?, 'APPROVED', ?, ?) returning order_approval_id",
                Long.class, approvalId, userId, chatId, messageId,
                legacyNow.plusMinutes(10), legacyNow, legacyNow);
        String executionId = UUID.randomUUID().toString();
        Long executionPk = jdbc.queryForObject(
                "insert into order_executions(execution_id, approval_id, user_id, account_id, environment, "
                        + "broker_code, status, requested_at, created_at, updated_at) values (?, ?, ?, 7, 'demo', "
                        + "'KIS', 'SUBMITTED', ?, ?, ?) returning order_execution_id",
                Long.class, executionId, approvalId, userId, legacyNow, legacyNow, legacyNow);
        Long orderId = jdbc.queryForObject(
                "insert into orders(order_approval_id, order_execution_id, user_id, account_id, environment, "
                        + "broker_code, symbol, stock_name, side, order_type, requested_quantity, requested_price, "
                        + "filled_quantity, filled_notional, status, state_version, jpa_version, created_at, updated_at) "
                        + "values (?, ?, ?, 7, 'demo', 'KIS', '005930', 'Test', 'BUY', 'LIMIT', 1, 100, 0, 0, "
                        + "'SUBMITTED', 0, 0, ?, ?) returning order_id",
                Long.class, approvalPk, executionPk, userId, Timestamp.from(nextAttemptAt), Timestamp.from(nextAttemptAt));
        OrderNotificationOutbox outbox = outboxRepository.saveAndFlush(OrderNotificationOutbox.pending(
                UUID.randomUUID(), orderId, userId, 0L,
                OrderNotificationOutbox.EVENT_TYPE_ORDER_STATE_CHANGED,
                OrderNotificationOutbox.PAYLOAD_VERSION,
                JsonNodeFactory.instance.objectNode(), nextAttemptAt
        ));
        Fixture fixture = new Fixture(userId, chatId, messageId, approvalId, executionId, orderId, outbox.getId());
        fixtures.add(fixture);
        return fixture;
    }

    private record Fixture(
            Long userId,
            Long chatId,
            Long messageId,
            String approvalId,
            String executionId,
            Long orderId,
            Long outboxId
    ) {
    }

}
