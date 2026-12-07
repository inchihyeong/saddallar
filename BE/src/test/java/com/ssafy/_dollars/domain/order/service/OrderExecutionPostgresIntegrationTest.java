package com.ssafy._dollars.domain.order.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.reset;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.coordination.UserKisOperationCoordinator;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheCleanupExecutionResult;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;
import com.ssafy._dollars.domain.account.service.AccountDisconnectService;
import com.ssafy._dollars.domain.account.service.KisTokenRefreshService;
import com.ssafy._dollars.domain.investment_bank.client.KisOrderClient;
import com.ssafy._dollars.domain.order.dto.response.OrderExecutionResponse;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderExecutionStatus;
import com.ssafy._dollars.domain.order.entity.ReconciliationJobStatus;
import com.ssafy._dollars.domain.order.repository.OrderExecutionRepository;
import java.time.Clock;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.UUID;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;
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
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

/**
 * PostgreSQL-only regression for the execution reservation race. It is skipped
 * unless TEST_POSTGRES_URL points at an explicitly supplied smoke database.
 */
@SpringBootTest
@ActiveProfiles("postgres-smoke")
@EnabledIfEnvironmentVariable(named = "TEST_POSTGRES_URL", matches = ".+")
class OrderExecutionPostgresIntegrationTest {

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private OrderExecutionService orderExecutionService;

    @Autowired
    private AccountDisconnectService accountDisconnectService;

    @Autowired
    private OrderExecutionTransactionService transactionService;

    @Autowired
    private DispatchAuthorizationTransactionService dispatchAuthorizationService;

    @Autowired
    private OrderExecutionRepository orderExecutionRepository;

    @Autowired
    private UserKisOperationCoordinator coordinator;

    @Autowired
    private Clock clock;

    @Autowired
    private CredentialEncryptionKeyRegistry keyRegistry;

    @Autowired
    private KisCredentialCrypto crypto;

    @MockitoBean
    private KisTokenRefreshService tokenRefreshService;

    @MockitoBean
    private KisOrderClient orderClient;

    @MockitoBean
    private RedisTokenCacheResilienceExecutor redisResilience;

    private Long userId;
    private Integer accountId;
    private Integer ibId;
    private boolean createdInvestmentBank;
    private String approvalId;

    @BeforeEach
    void setUpFixture() {
        reset(tokenRefreshService, orderClient, redisResilience);
        given(redisResilience.executeDelete(any()))
                .willReturn(RedisTokenCacheCleanupExecutionResult.ALREADY_ABSENT);
        LocalDateTime now = LocalDateTime.ofInstant(clock.instant(), ZoneId.systemDefault()).withNano(0);
        String suffix = UUID.randomUUID().toString();
        String providerUserId = "execution-lock-test-" + suffix;
        approvalId = "execution-lock-" + suffix;

        userId = jdbcTemplate.queryForObject(
                "insert into users(provider, provider_user_id, user_name, role, created_at, updated_at) "
                        + "values ('GOOGLE', ?, 'Execution lock test user', 'USER', ?, ?) returning user_id",
                Long.class,
                providerUserId,
                now,
                now
        );
        List<Integer> existingKisBanks = jdbcTemplate.query(
                "select ib_id from ibs where ib_code = 'KIS' order by ib_id limit 1",
                (rs, rowNum) -> rs.getInt(1)
        );
        if (existingKisBanks.isEmpty()) {
            ibId = jdbcTemplate.queryForObject(
                    "insert into ibs(ib_name, ib_code) values ('KIS', 'KIS') returning ib_id",
                    Integer.class
            );
            createdInvestmentBank = true;
        } else {
            ibId = existingKisBanks.get(0);
            createdInvestmentBank = false;
        }

        String keyId = keyRegistry.currentKeyId();
        byte[] key = keyRegistry.currentKey();
        byte[] encryptedAppKey = crypto.encrypt(key, "app-key", userId, ibId, "demo", "01", keyId,
                CredentialField.APP_KEY);
        byte[] encryptedSecretKey = crypto.encrypt(key, "secret-key", userId, ibId, "demo", "01", keyId,
                CredentialField.SECRET_KEY);
        byte[] encryptedAccountNumber = crypto.encrypt(key, "01234567", userId, ibId, "demo", "01", keyId,
                CredentialField.ACCOUNT_NUMBER);
        accountId = jdbcTemplate.queryForObject(
                "insert into accounts(user_id, ib_id, trading_environment, account_product_code, "
                        + "encrypted_app_key, encrypted_secret_key, encrypted_account_number, "
                        + "encryption_format_version, encryption_key_id, created_at, updated_at) "
                        + "values (?, ?, 'demo', '01', ?, ?, ?, 1, ?, ?, ?) returning account_id",
                Integer.class,
                userId,
                ibId,
                encryptedAppKey,
                encryptedSecretKey,
                encryptedAccountNumber,
                keyId,
                now,
                now
        );

        Long chatId = jdbcTemplate.queryForObject(
                "insert into chats(user_id, chat_title, created_at, updated_at, is_deleted) "
                        + "values (?, 'Execution lock test chat', ?, ?, false) returning chat_id",
                Long.class,
                userId,
                now,
                now
        );
        Long messageId = jdbcTemplate.queryForObject(
                "insert into messages(chat_id, role, content, created_at, updated_at, is_deleted) "
                        + "values (?, 'ASSISTANT', 'Execution lock test message', ?, ?, false) returning message_id",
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
                        + "false, 100, null, false, null, null, '[]', ?, 'APPROVED', ?, ?)",
                approvalId,
                userId,
                chatId,
                messageId,
                now.plusMinutes(10),
                now,
                now
        );

        given(tokenRefreshService.refresh(userId)).willReturn("access-token");
    }

    @AfterEach
    void tearDownFixture() {
        if (approvalId == null) {
            return;
        }
        jdbcTemplate.update(
                "delete from orders where order_approval_id = "
                        + "(select order_approval_id from order_approvals where approval_id = ?)",
                approvalId
        );
        jdbcTemplate.update("delete from order_executions where approval_id = ?", approvalId);
        jdbcTemplate.update("delete from order_approvals where approval_id = ?", approvalId);
        jdbcTemplate.update("delete from accounts where account_id = ?", accountId);
        jdbcTemplate.update("delete from users where user_id = ?", userId);
        if (createdInvestmentBank) {
            jdbcTemplate.update("delete from ibs where ib_id = ?", ibId);
        }
    }

    @Test
    void concurrentExecutionReservationCallsKisOnce() throws Exception {
        CountDownLatch workersReady = new CountDownLatch(2);
        CountDownLatch start = new CountDownLatch(1);
        CountDownLatch kisEntered = new CountDownLatch(1);
        CountDownLatch releaseKis = new CountDownLatch(1);
        doAnswer(invocation -> {
            kisEntered.countDown();
            assertThat(releaseKis.await(10, TimeUnit.SECONDS)).isTrue();
            return KisOrderClient.KisOrderResult.submitted("broker-order-1");
        }).when(orderClient).placeOrder(any());

        ExecutorService executor = Executors.newFixedThreadPool(2);
        try {
            Future<OrderExecutionResponse> first = executor.submit(
                    () -> executeConcurrently(workersReady, start));
            Future<OrderExecutionResponse> second = executor.submit(
                    () -> executeConcurrently(workersReady, start));
            assertThat(workersReady.await(10, TimeUnit.SECONDS)).isTrue();
            start.countDown();
            assertThat(kisEntered.await(20, TimeUnit.SECONDS)).isTrue();
            releaseKis.countDown();

            assertThat(first.get(20, TimeUnit.SECONDS)).isNotNull();
            assertThat(second.get(20, TimeUnit.SECONDS)).isNotNull();
        } finally {
            releaseKis.countDown();
            executor.shutdownNow();
        }

        verify(orderClient, times(1)).placeOrder(any());
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from order_executions where approval_id = ?",
                Long.class,
                approvalId
        )).isEqualTo(1L);
        assertThat(jdbcTemplate.queryForObject(
                "select status from order_executions where approval_id = ?",
                String.class,
                approvalId
        )).isEqualTo(OrderExecutionStatus.SUBMITTED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        )).isEqualTo(1L);
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.approval_id = ?",
                Long.class,
                approvalId
        )).isEqualTo(1L);
        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                String.class,
                approvalId
        )).isEqualTo(OrderStatus.SUBMITTED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select j.status from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.approval_id = ?",
                String.class,
                approvalId
        )).isEqualTo(ReconciliationJobStatus.PENDING.name());
        assertThat(jdbcTemplate.queryForObject(
                "select last_trigger_reason from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.approval_id = ?",
                String.class,
                approvalId
        )).isEqualTo("HTTP_SUBMITTED");
    }

    @Test
    void orderSubmissionHoldsUserLockWhileDisconnectWaitsAndHistorySurvives() throws Exception {
        CountDownLatch kisEntered = new CountDownLatch(1);
        CountDownLatch releaseKis = new CountDownLatch(1);
        AtomicBoolean transactionActiveDuringKis = new AtomicBoolean(true);
        AtomicBoolean dispatchMarkerCommittedDuringKis = new AtomicBoolean(false);
        doAnswer(invocation -> {
            transactionActiveDuringKis.set(TransactionSynchronizationManager.isActualTransactionActive());
            dispatchMarkerCommittedDuringKis.set(Boolean.TRUE.equals(jdbcTemplate.queryForObject(
                    "select dispatch_authorized_at is not null from order_executions where approval_id = ?",
                    Boolean.class,
                    approvalId
            )));
            kisEntered.countDown();
            assertThat(releaseKis.await(10, TimeUnit.SECONDS)).isTrue();
            return KisOrderClient.KisOrderResult.submitted("broker-order-coordinated");
        }).when(orderClient).placeOrder(any());

        ExecutorService executor = Executors.newFixedThreadPool(2);
        try {
            Future<OrderExecutionResponse> order = executor.submit(
                    () -> orderExecutionService.execute(userId, approvalId));
            assertThat(kisEntered.await(20, TimeUnit.SECONDS)).isTrue();

            Future<com.ssafy._dollars.domain.account.service.AccountDisconnectResult> disconnect = executor.submit(
                    () -> accountDisconnectService.disconnect(userId));
            Thread.sleep(100);
            assertThat(disconnect).isNotDone();

            releaseKis.countDown();
            assertThat(order.get(20, TimeUnit.SECONDS).status())
                    .isEqualTo(OrderExecutionStatus.SUBMITTED);
            assertThat(disconnect.get(20, TimeUnit.SECONDS).disconnected()).isTrue();
        } finally {
            releaseKis.countDown();
            executor.shutdownNow();
        }

        assertThat(transactionActiveDuringKis).isFalse();
        assertThat(dispatchMarkerCommittedDuringKis).isTrue();
        verify(orderClient, times(1)).placeOrder(any());
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from accounts where account_id = ?", Long.class, accountId
        )).isZero();
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from order_executions where approval_id = ?", Long.class, approvalId
        )).isEqualTo(1L);
        assertThat(jdbcTemplate.queryForObject(
                "select status from order_executions where approval_id = ?", String.class, approvalId
        )).isEqualTo(OrderExecutionStatus.SUBMITTED.name());
    }

    @Test
    void disconnectWinningAfterReservePreventsKisCall() throws Exception {
        CountDownLatch tokenEntered = new CountDownLatch(1);
        CountDownLatch releaseToken = new CountDownLatch(1);
        doAnswer(invocation -> {
            tokenEntered.countDown();
            assertThat(releaseToken.await(10, TimeUnit.SECONDS)).isTrue();
            return "access-token";
        }).when(tokenRefreshService).refresh(userId);

        ExecutorService executor = Executors.newSingleThreadExecutor();
        try {
            Future<OrderExecutionResponse> order = executor.submit(
                    () -> orderExecutionService.execute(userId, approvalId));
            assertThat(tokenEntered.await(20, TimeUnit.SECONDS)).isTrue();

            assertThat(accountDisconnectService.disconnect(userId).disconnected()).isTrue();
            releaseToken.countDown();

            assertThat(order.get(20, TimeUnit.SECONDS).status())
                    .isEqualTo(OrderExecutionStatus.REJECTED);
        } finally {
            releaseToken.countDown();
            executor.shutdownNow();
        }

        verify(orderClient, times(0)).placeOrder(any());
        assertThat(jdbcTemplate.queryForObject(
                "select failure_code from order_executions where approval_id = ?", String.class, approvalId
        )).isEqualTo("ACCOUNT_NOT_AVAILABLE");
        assertThat(jdbcTemplate.queryForObject(
                "select status from order_executions where approval_id = ?", String.class, approvalId
        )).isEqualTo(OrderExecutionStatus.PRECONDITION_FAILED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                String.class,
                approvalId
        )).isEqualTo(OrderStatus.FAILED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.finalization_reason from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                String.class,
                approvalId
        )).isEqualTo("NO_EXTERNAL_CALL");
        assertThat(jdbcTemplate.queryForObject(
                "select dispatch_authorized_at from order_executions where approval_id = ?",
                java.sql.Timestamp.class,
                approvalId
        )).isNull();
    }

    @Test
    void reserveCreatesOneSubmittingOrderAndIdleJob() {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);

        assertThat(reservation.callRequired()).isTrue();
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        )).isEqualTo(1L);
        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                String.class,
                approvalId
        )).isEqualTo(OrderStatus.SUBMITTING.name());
        assertThat(jdbcTemplate.queryForObject(
                "select filled_quantity from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        )).isZero();
        assertThat(jdbcTemplate.queryForObject(
                "select filled_notional from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        )).isZero();
        assertThat(jdbcTemplate.queryForObject(
                "select state_version from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        )).isZero();
        assertThat(jdbcTemplate.queryForObject(
                "select broker_remaining_quantity from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        )).isNull();
        assertThat(jdbcTemplate.queryForObject(
                "select o.notification_baselined_at = o.created_at from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Boolean.class,
                approvalId
        )).isTrue();
        assertThat(jdbcTemplate.queryForObject(
                "select requested_price from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        )).isEqualTo(100L);
        assertThat(jdbcTemplate.queryForObject(
                "select trade_date from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                java.sql.Date.class,
                approvalId
        )).isNull();
        assertThat(jdbcTemplate.queryForObject(
                "select j.status from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.approval_id = ?",
                String.class,
                approvalId
        )).isEqualTo(ReconciliationJobStatus.IDLE.name());

        OrderExecutionReservation repeated = transactionService.reserve(userId, approvalId);
        assertThat(repeated.callRequired()).isFalse();
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        )).isEqualTo(1L);
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.approval_id = ?",
                Long.class,
                approvalId
        )).isEqualTo(1L);
    }

    @Test
    void marketReservationStoresNoAuthoritativeRequestedPrice() {
        jdbcTemplate.update(
                "update order_approvals set order_type = 'MARKET', price = null where approval_id = ?",
                approvalId
        );

        transactionService.reserve(userId, approvalId);

        assertThat(jdbcTemplate.queryForObject(
                "select o.requested_price from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        )).isNull();
        assertThat(jdbcTemplate.queryForObject(
                "select o.trade_date from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                java.sql.Date.class,
                approvalId
        )).isNull();
        assertThat(jdbcTemplate.queryForObject(
                "select o.environment from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                String.class,
                approvalId
        )).isEqualTo("demo");
    }

    @Test
    void concurrentDispatchCasGrantsExactlyOneCaller() throws Exception {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);
        CountDownLatch ready = new CountDownLatch(2);
        CountDownLatch start = new CountDownLatch(1);
        ExecutorService executor = Executors.newFixedThreadPool(2);
        try {
            Future<DispatchAuthorizationResult> first = executor.submit(() -> authorizeConcurrently(
                    reservation.executionId(), ready, start));
            Future<DispatchAuthorizationResult> second = executor.submit(() -> authorizeConcurrently(
                    reservation.executionId(), ready, start));
            assertThat(ready.await(10, TimeUnit.SECONDS)).isTrue();
            start.countDown();
            List<DispatchAuthorizationResult> results = List.of(
                    first.get(20, TimeUnit.SECONDS), second.get(20, TimeUnit.SECONDS));
            assertThat(results).containsExactlyInAnyOrder(
                    DispatchAuthorizationResult.GRANTED, DispatchAuthorizationResult.DENIED);
        } finally {
            start.countDown();
            executor.shutdownNow();
        }

        assertThat(dispatchAuthorizationService.authorize(reservation.executionId()))
                .isEqualTo(DispatchAuthorizationResult.DENIED);
        assertThat(jdbcTemplate.queryForObject(
                "select count(*) from order_executions where execution_id = ? and dispatch_authorized_at is not null",
                Long.class,
                reservation.executionId()
        )).isEqualTo(1L);
        verify(orderClient, times(0)).placeOrder(any());
    }

    @Test
    void repeatedHttpSuccessDoesNotIncrementOrderStateVersionTwice() {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);
        assertThat(dispatchAuthorizationService.authorize(reservation.executionId()))
                .isEqualTo(DispatchAuthorizationResult.GRANTED);
        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.submitted("broker-idempotent"));
        Long versionAfterFirst = jdbcTemplate.queryForObject(
                "select o.state_version from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        );

        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.submitted("broker-idempotent"));

        assertThat(jdbcTemplate.queryForObject(
                "select o.state_version from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.approval_id = ?",
                Long.class,
                approvalId
        )).isEqualTo(versionAfterFirst);
        assertThat(jdbcTemplate.queryForObject(
                "select trigger_count from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.approval_id = ?",
                Long.class,
                approvalId
        )).isEqualTo(1L);
    }

    @Test
    void definitiveBrokerRejectionFinalizesOrderAndExecutionSeparately() {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);
        dispatchAuthorizationService.authorize(reservation.executionId());

        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.brokerRejected("KIS_ORDER_REJECTED"));

        assertThat(jdbcTemplate.queryForObject(
                "select status from order_executions where execution_id = ?", String.class,
                reservation.executionId()))
                .isEqualTo(OrderExecutionStatus.BROKER_REJECTED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(OrderStatus.REJECTED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.finalization_reason from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo("BROKER_REJECTED");
    }

    @Test
    void authorizationExceptionAfterMarkerCommitIsPreconditionFailureWithoutReconciliationTrigger() {
        DispatchAuthorizationTransactionService throwsAfterCommittedCas =
                new DispatchAuthorizationTransactionService(orderExecutionRepository, clock) {
                    @Override
                    public DispatchAuthorizationResult authorize(String executionId) {
                        assertThat(dispatchAuthorizationService.authorize(executionId))
                                .isEqualTo(DispatchAuthorizationResult.GRANTED);
                        throw new IllegalStateException("simulated lost CAS return after commit");
                    }
                };
        OrderExecutionService service = new OrderExecutionService(
                transactionService, throwsAfterCommittedCas, tokenRefreshService, orderClient, coordinator);

        OrderExecutionResponse response = service.execute(userId, approvalId);
        String executionId = response.executionId();

        assertThat(response.status()).isEqualTo(OrderExecutionStatus.REJECTED);
        assertThat(jdbcTemplate.queryForObject(
                "select status from order_executions where execution_id = ?", String.class,
                executionId))
                .isEqualTo(OrderExecutionStatus.PRECONDITION_FAILED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select failure_code from order_executions where execution_id = ?", String.class,
                executionId))
                .isEqualTo("DISPATCH_AUTHORIZATION_FAILED_BEFORE_CALL");
        assertThat(jdbcTemplate.queryForObject(
                "select resolution_source from order_executions where execution_id = ?", String.class,
                executionId))
                .isEqualTo("RECOVERY");
        assertThat(jdbcTemplate.queryForObject(
                "select dispatch_authorized_at is not null from order_executions where execution_id = ?",
                Boolean.class,
                executionId))
                .isTrue();
        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                executionId))
                .isEqualTo(OrderStatus.FAILED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.finalization_reason from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                executionId))
                .isEqualTo("NO_EXTERNAL_CALL");
        assertThat(jdbcTemplate.queryForObject(
                "select j.status from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                String.class,
                executionId))
                .isEqualTo(ReconciliationJobStatus.IDLE.name());
        assertThat(jdbcTemplate.queryForObject(
                "select j.trigger_count from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                Long.class,
                executionId))
                .isZero();
        verify(orderClient, times(0)).placeOrder(any());
    }

    @Test
    void authorizationExceptionWithoutMarkerIsAlsoPreconditionFailure() {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);

        transactionService.resolveAuthorizationFailure(reservation.executionId());

        assertThat(jdbcTemplate.queryForObject(
                "select status from order_executions where execution_id = ?", String.class,
                reservation.executionId()))
                .isEqualTo(OrderExecutionStatus.PRECONDITION_FAILED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select dispatch_authorized_at from order_executions where execution_id = ?",
                java.sql.Timestamp.class,
                reservation.executionId()))
                .isNull();
        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(OrderStatus.FAILED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select j.status from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(ReconciliationJobStatus.IDLE.name());
        verify(orderClient, times(0)).placeOrder(any());
    }

    @Test
    void lateUnknownAfterBrokerRejectionDoesNotWakeReconciliationJob() {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);
        dispatchAuthorizationService.authorize(reservation.executionId());
        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS"));
        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.brokerRejected("APBK0013"));

        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.unknown("LATE_UNKNOWN"));

        assertThat(jdbcTemplate.queryForObject(
                "select status from order_executions where execution_id = ?", String.class,
                reservation.executionId()))
                .isEqualTo(OrderExecutionStatus.BROKER_REJECTED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(OrderStatus.REJECTED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select j.status from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(ReconciliationJobStatus.IDLE.name());
        assertThat(jdbcTemplate.queryForObject(
                "select j.trigger_count from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                Long.class,
                reservation.executionId()))
                .isEqualTo(1L);
        assertThat(jdbcTemplate.queryForObject(
                "select j.last_trigger_reason from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo("HTTP_UNKNOWN");
    }

    @Test
    void unknownCanBeResolvedByLateDefinitiveBrokerRejection() {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);
        dispatchAuthorizationService.authorize(reservation.executionId());
        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS"));

        assertThat(jdbcTemplate.queryForObject(
                "select status from order_executions where execution_id = ?", String.class,
                reservation.executionId()))
                .isEqualTo(OrderExecutionStatus.UNKNOWN.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(OrderStatus.UNKNOWN.name());
        assertThat(jdbcTemplate.queryForObject(
                "select j.status from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(ReconciliationJobStatus.PENDING.name());
        assertThat(jdbcTemplate.queryForObject(
                "select j.last_trigger_reason from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo("HTTP_UNKNOWN");
        assertThat(jdbcTemplate.queryForObject(
                "select trigger_count from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                Long.class,
                reservation.executionId()))
                .isEqualTo(1L);

        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.brokerRejected("APBK0013"));

        assertThat(jdbcTemplate.queryForObject(
                "select status from order_executions where execution_id = ?", String.class,
                reservation.executionId()))
                .isEqualTo(OrderExecutionStatus.BROKER_REJECTED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(OrderStatus.REJECTED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.finalization_reason from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo("BROKER_REJECTED");
        assertThat(jdbcTemplate.queryForObject(
                "select o.finalized_at is not null from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                Boolean.class,
                reservation.executionId()))
                .isTrue();
        assertThat(jdbcTemplate.queryForObject(
                "select j.status from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(ReconciliationJobStatus.IDLE.name());
        assertThat(jdbcTemplate.queryForObject(
                "select dirty from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                Boolean.class,
                reservation.executionId()))
                .isFalse();
        assertThat(jdbcTemplate.queryForObject(
                "select next_attempt_at is null and backoff_until is null "
                        + "and claim_token is null and lease_until is null "
                        + "from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                Boolean.class,
                reservation.executionId()))
                .isTrue();
        assertThat(jdbcTemplate.queryForObject(
                "select trigger_count from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                Long.class,
                reservation.executionId()))
                .isEqualTo(1L);
        assertThat(jdbcTemplate.queryForObject(
                "select last_trigger_reason from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo("HTTP_UNKNOWN");
    }

    @Test
    void unknownCanBeResolvedByLateHttpSubmission() {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);
        dispatchAuthorizationService.authorize(reservation.executionId());
        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS"));

        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.submitted("broker-late-resolution"));

        assertThat(jdbcTemplate.queryForObject(
                "select status from order_executions where execution_id = ?", String.class,
                reservation.executionId()))
                .isEqualTo(OrderExecutionStatus.SUBMITTED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(OrderStatus.SUBMITTED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select j.status from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(ReconciliationJobStatus.PENDING.name());
        assertThat(jdbcTemplate.queryForObject(
                "select j.last_trigger_reason from order_reconciliation_jobs j join orders o using (order_id) "
                        + "join order_executions e on e.order_execution_id = o.order_execution_id "
                        + "where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo("HTTP_SUBMITTED");
    }

    @Test
    void lateHttpSuccessDoesNotRegressMoreAdvancedOrderState() {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);
        dispatchAuthorizationService.authorize(reservation.executionId());
        jdbcTemplate.update(
                "update orders set status = 'FILLED', filled_quantity = requested_quantity, "
                        + "filled_notional = requested_quantity * requested_price, state_version = 4 "
                        + "where order_execution_id = (select order_execution_id from order_executions "
                        + "where execution_id = ?)",
                reservation.executionId()
        );

        transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.submitted("broker-late-http"));

        assertThat(jdbcTemplate.queryForObject(
                "select o.status from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo(OrderStatus.FILLED.name());
        assertThat(jdbcTemplate.queryForObject(
                "select o.external_order_id from orders o join order_executions e "
                        + "on e.order_execution_id = o.order_execution_id where e.execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo("broker-late-http");
    }

    @Test
    void completionCannotSilentlyOverwriteAnExistingBrokerOrderId() {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);
        dispatchAuthorizationService.authorize(reservation.executionId());
        jdbcTemplate.update(
                "update order_executions set external_order_id = 'existing-id' where execution_id = ?",
                reservation.executionId()
        );

        assertThatThrownBy(() -> transactionService.completeHttpResult(
                reservation.executionId(), KisOrderClient.KisOrderResult.submitted("different-id")))
                .isInstanceOf(IllegalStateException.class);

        assertThat(jdbcTemplate.queryForObject(
                "select external_order_id from order_executions where execution_id = ?",
                String.class,
                reservation.executionId()))
                .isEqualTo("existing-id");
    }

    private DispatchAuthorizationResult authorizeConcurrently(
            String executionId,
            CountDownLatch ready,
            CountDownLatch start
    ) throws InterruptedException {
        ready.countDown();
        assertThat(start.await(10, TimeUnit.SECONDS)).isTrue();
        return dispatchAuthorizationService.authorize(executionId);
    }

    private OrderExecutionResponse executeConcurrently(
            CountDownLatch workersReady,
            CountDownLatch start
    ) throws InterruptedException {
        workersReady.countDown();
        assertThat(start.await(10, TimeUnit.SECONDS)).isTrue();
        return orderExecutionService.execute(userId, approvalId);
    }
}
