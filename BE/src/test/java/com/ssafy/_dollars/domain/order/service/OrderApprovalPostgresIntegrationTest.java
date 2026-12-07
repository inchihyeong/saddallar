package com.ssafy._dollars.domain.order.service;

import static org.assertj.core.api.Assertions.assertThat;

import com.ssafy._dollars.domain.order.entity.ApprovalStatus;
import java.time.Clock;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;

/**
 * Runs only when the repository's PostgreSQL smoke-test environment is configured.
 * The service's PESSIMISTIC_WRITE lookup is the correctness boundary for the
 * double-click approval race; this test must not be reduced to an H2-only lock test.
 */
@SpringBootTest
@ActiveProfiles("postgres-smoke")
@EnabledIfEnvironmentVariable(named = "TEST_POSTGRES_URL", matches = ".+")
class OrderApprovalPostgresIntegrationTest {

    private static final String APPROVAL_ID = "approval-lock-test";

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private OrderApprovalService orderApprovalService;

    @Autowired
    private Clock clock;

    private Long userId;
    private Long chatId;
    private Long messageId;

    @BeforeEach
    void setUpFixture() {
        LocalDateTime now = LocalDateTime.ofInstant(clock.instant(), ZoneId.systemDefault()).withNano(0);
        String providerUserId = "approval-lock-test-" + UUID.randomUUID();
        userId = jdbcTemplate.queryForObject(
                "insert into users(provider, provider_user_id, user_name, role, created_at, updated_at) "
                        + "values ('GOOGLE', ?, 'Approval lock test user', 'USER', ?, ?) returning user_id",
                Long.class,
                providerUserId,
                now,
                now
        );
        chatId = jdbcTemplate.queryForObject(
                "insert into chats(user_id, chat_title, created_at, updated_at, is_deleted) "
                        + "values (?, 'Approval lock test chat', ?, ?, false) returning chat_id",
                Long.class,
                userId,
                now,
                now
        );
        messageId = jdbcTemplate.queryForObject(
                "insert into messages(chat_id, role, content, created_at, updated_at, is_deleted) "
                        + "values (?, 'ASSISTANT', 'Approval lock test message', ?, ?, false) returning message_id",
                Long.class,
                chatId,
                now,
                now
        );
        jdbcTemplate.update(
                "insert into order_approvals(approval_id, user_id, chat_id, message_id, environment, "
                        + "symbol, stock_name, side, quantity, order_type, price, estimated_amount, "
                        + "is_estimate, reference_price, worst_case_amount, is_full_sell, profit_loss, "
                        + "profit_loss_rate, warnings, expires_at, status, created_at, updated_at) "
                        + "values (?, ?, ?, ?, 'DEMO', '005930', 'Test', 'BUY', 1, 'LIMIT', 100, 100, "
                        + "false, 100, null, false, null, null, '[]', ?, 'READY', ?, ?)",
                APPROVAL_ID,
                userId,
                chatId,
                messageId,
                now.plusMinutes(10),
                now,
                now
        );
    }

    @AfterEach
    void tearDownFixture() {
        if (userId != null) {
            jdbcTemplate.update("delete from users where user_id = ?", userId);
        }
    }

    @Test
    void concurrentDoubleClickReturnsApprovedForBothRequestsAndStoresOneRow() throws Exception {
        ExecutorService executor = Executors.newFixedThreadPool(2);
        CountDownLatch ready = new CountDownLatch(2);
        CountDownLatch start = new CountDownLatch(1);
        try {
            Future<ApprovalStatus> first = executor.submit(() -> approveConcurrently(ready, start));
            Future<ApprovalStatus> second = executor.submit(() -> approveConcurrently(ready, start));

            assertThat(ready.await(10, TimeUnit.SECONDS)).isTrue();
            start.countDown();

            assertThat(List.of(
                    first.get(20, TimeUnit.SECONDS),
                    second.get(20, TimeUnit.SECONDS)
            )).containsExactlyInAnyOrder(ApprovalStatus.APPROVED, ApprovalStatus.APPROVED);
        } finally {
            executor.shutdownNow();
        }

        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from order_approvals where approval_id = ?",
                Long.class,
                APPROVAL_ID
        )).isEqualTo(1L);
        assertThat(jdbcTemplate.queryForObject(
                "select status from order_approvals where approval_id = ?",
                String.class,
                APPROVAL_ID
        )).isEqualTo(ApprovalStatus.APPROVED.name());
    }

    private ApprovalStatus approveConcurrently(
            CountDownLatch ready,
            CountDownLatch start
    ) throws InterruptedException {
        ready.countDown();
        assertThat(start.await(10, TimeUnit.SECONDS)).isTrue();
        return orderApprovalService.approve(userId, APPROVAL_ID).status();
    }
}
