package com.ssafy._dollars.domain.order.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.ReconciliationTriggerReason;
import com.ssafy._dollars.domain.order.entity.ReconciliationJobStatus;
import com.ssafy._dollars.domain.order.reconciliation.BrokerCancellationState;
import com.ssafy._dollars.domain.order.reconciliation.BrokerOrderSnapshot;
import com.ssafy._dollars.domain.order.reconciliation.OrderReconciliationApplyResult;
import com.ssafy._dollars.domain.order.repository.OrderReconciliationJobRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;

/** PostgreSQL-only claim/fencing/apply tests; run only against a disposable TEST_POSTGRES_URL. */
@SpringBootTest
@ActiveProfiles("postgres-smoke")
@EnabledIfEnvironmentVariable(named = "TEST_POSTGRES_URL", matches = ".+")
class OrderReconciliationPostgresIntegrationTest {

    private static final LocalDate TRADE_DATE = LocalDate.of(2026, 9, 22);

    @Autowired private JdbcTemplate jdbc;
    @Autowired private OrderReconciliationClaimService claimService;
    @Autowired private OrderReconciliationApplyTransactionService applyService;
    @Autowired private OrderReconciliationFailureTransactionService failureService;
    @Autowired private OrderReconciliationLeaseRecoveryService leaseRecoveryService;
    @Autowired private OrderReconciliationRepairService repairService;
    @Autowired private OrderRepository orderRepository;
    @Autowired private OrderReconciliationJobRepository jobRepository;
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
    void postgresSkipLockedAllowsOnlyOneConcurrentClaimForOneJob() throws Exception {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(5), null);
        List<List<ClaimedReconciliationJob>> results = raceClaims(2, 1, now);

        List<ClaimedReconciliationJob> claimed = results.stream().flatMap(List::stream).toList();
        assertThat(claimed).hasSize(1);
        assertThat(claimed.get(0).orderId()).isEqualTo(fixture.orderId());
        assertThat(jdbc.queryForMap("select status, dirty, claim_token, claim_generation, lease_until " +
                "from order_reconciliation_jobs where order_id = ?", fixture.orderId()))
                .containsEntry("status", "RUNNING")
                .containsEntry("dirty", false)
                .containsEntry("claim_generation", 1L);
        assertThat(jdbc.queryForObject("select claim_token from order_reconciliation_jobs where order_id = ?",
                UUID.class, fixture.orderId())).isEqualTo(claimed.get(0).claimToken());
    }

    @Test
    void concurrentBatchClaimsAreDisjointAndClaimAllDueRows() throws Exception {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        List<Fixture> batch = new ArrayList<>();
        for (int i = 0; i < 4; i++) {
            batch.add(fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(3), null));
        }

        List<List<ClaimedReconciliationJob>> results = raceClaims(2, 2, now);
        List<Long> claimedIds = results.stream().flatMap(List::stream)
                .map(ClaimedReconciliationJob::orderId).toList();
        assertThat(claimedIds).hasSize(4).doesNotHaveDuplicates()
                .containsExactlyInAnyOrderElementsOf(batch.stream().map(Fixture::orderId).toList());
        for (Fixture fixture : batch) {
            assertThat(jdbc.queryForObject("select status from order_reconciliation_jobs where order_id = ?",
                    String.class, fixture.orderId())).isEqualTo("RUNNING");
        }
    }

    @Test
    void claimIsCommittedBeforeTheClaimResultReturnsEvenInsideAnOuterTransaction() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(1), null);
        TransactionTemplate outer = new TransactionTemplate(transactionManager);
        AtomicReference<ClaimedReconciliationJob> claimRef = new AtomicReference<>();
        outer.executeWithoutResult(status -> {
            claimRef.set(claimService.claimDue(1, now).get(0));
            status.setRollbackOnly();
        });

        assertThat(claimRef.get()).isNotNull();
        assertThat(jdbc.queryForObject("select status from order_reconciliation_jobs where order_id = ?",
                String.class, fixture.orderId())).isEqualTo("RUNNING");
        assertThat(jdbc.queryForObject("select claim_token from order_reconciliation_jobs where order_id = ?",
                UUID.class, fixture.orderId())).isEqualTo(claimRef.get().claimToken());
    }

    @Test
    void skipLockedClaimMovesPastAnotherTransactionLockedCandidate() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture locked = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(2), null);
        Fixture available = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(1), null);
        TransactionTemplate outer = new TransactionTemplate(transactionManager);
        outer.executeWithoutResult(status -> {
            jdbc.queryForObject("select order_id from order_reconciliation_jobs where order_id = ? for update",
                    Long.class, locked.orderId());
            List<ClaimedReconciliationJob> claims = claimService.claimDue(1, now);
            assertThat(claims).hasSize(1);
            assertThat(claims.get(0).orderId()).isEqualTo(available.orderId());
        });
        assertThat(jdbc.queryForObject("select status from order_reconciliation_jobs where order_id = ?",
                String.class, locked.orderId())).isEqualTo("PENDING");
        assertThat(jdbc.queryForObject("select status from order_reconciliation_jobs where order_id = ?",
                String.class, available.orderId())).isEqualTo("RUNNING");
    }

    @Test
    void claimEligibilityHonorsStatusDueTimeAndBackoffButTreatsNullNextAttemptAsDue() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture due = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(2), null);
        Fixture nullNextAttempt = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, null, null);
        fixture("IDLE", OrderStatus.SUBMITTED, 0, 0, null, null, null, null);
        fixture("SUSPENDED", OrderStatus.SUBMITTED, 0, 0, null, null, null, null);
        fixture("RUNNING", OrderStatus.SUBMITTED, 0, 0, null, null, null, null);
        Fixture future = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.plusSeconds(30), null);
        Fixture backedOff = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null,
                now.minusSeconds(1), now.plusSeconds(30));

        List<Long> claimed = claimService.claimDue(20, now).stream()
                .map(ClaimedReconciliationJob::orderId).toList();
        assertThat(claimed).containsExactlyInAnyOrder(due.orderId(), nullNextAttempt.orderId());
        assertThat(claimed).doesNotContain(future.orderId(), backedOff.orderId());
    }

    @Test
    void retryFailureSetsExponentialHardBackoffAndTriggerCannotBypassIt() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now, null);
        ClaimedReconciliationJob claim = onlyClaim(now);

        var retry = failureService.retry(claim, "TRANSPORT_FAILURE", false, now.plusMillis(1));

        assertThat(retry).isInstanceOf(FencedReconciliationFailureResult.RetryScheduled.class)
                .extracting(value -> ((FencedReconciliationFailureResult.RetryScheduled) value).retryAt())
                .isEqualTo(now.plusMillis(1).plusSeconds(2));
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(job.getConsecutiveFailureCount()).isEqualTo(1);
        assertThat(job.getLastErrorCode()).isEqualTo("TRANSPORT_FAILURE");
        assertThat(job.getNextAttemptAt()).isEqualTo(job.getBackoffUntil());
        assertThat(job.getClaimToken()).isNull();
        assertThat(job.getLeaseUntil()).isNull();

        TransactionTemplate tx = new TransactionTemplate(transactionManager);
        tx.executeWithoutResult(status -> jobRepository.findByOrderIdForUpdate(fixture.orderId()).orElseThrow()
                .trigger(com.ssafy._dollars.domain.order.entity.ReconciliationTriggerReason.HTTP_UNKNOWN,
                        now.plusSeconds(1)));
        var afterTrigger = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(afterTrigger.getNextAttemptAt()).isEqualTo(now.plusSeconds(1));
        assertThat(afterTrigger.getBackoffUntil()).isEqualTo(now.plusMillis(1).plusSeconds(2));
        assertThat(claimService.claimDue(1, now.plusSeconds(1))).isEmpty();
        assertThat(claimService.claimDue(1, now.plusSeconds(3))).hasSize(1);
    }

    @Test
    void rateLimitUsesConfiguredMinimumAndDirtyTriggerDoesNotBypassFailureBackoff() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now, null);
        ClaimedReconciliationJob claim = onlyClaim(now);
        TransactionTemplate tx = new TransactionTemplate(transactionManager);
        tx.executeWithoutResult(status -> jobRepository.findByOrderIdForUpdate(fixture.orderId()).orElseThrow()
                .trigger(com.ssafy._dollars.domain.order.entity.ReconciliationTriggerReason.HTTP_UNKNOWN,
                        now.plusMillis(1)));
        var retry = failureService.retry(claim, "RATE_LIMITED", true, now.plusMillis(2));

        assertThat(retry).isEqualTo(new FencedReconciliationFailureResult.RetryScheduled(
                "RATE_LIMITED", 1, now.plusMillis(2).plusSeconds(30), now.plusMillis(2).plusSeconds(30)));
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getDirty()).isFalse();
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(job.getConsecutiveFailureCount()).isEqualTo(1);
        assertThat(claimService.claimDue(1, now.plusSeconds(10))).isEmpty();
        assertThat(claimService.claimDue(1, now.plusSeconds(31))).hasSize(1);
    }

    @Test
    void applyTransactionCommitsIndependentlyOfAnOuterTransaction() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(1), null);
        ClaimedReconciliationJob claim = onlyClaim(now);
        TransactionTemplate outer = new TransactionTemplate(transactionManager);
        outer.executeWithoutResult(status -> {
            assertThat(applyService.applySnapshot(claim,
                    snapshot(fixture, "005930", 3, 210_000, "70000", 7, null,
                            BrokerCancellationState.UNKNOWN), now.plusSeconds(1)))
                    .isInstanceOf(OrderReconciliationApplyResult.Applied.class);
            status.setRollbackOnly();
        });

        assertThat(orderRepository.findById(fixture.orderId()).orElseThrow().getStatus())
                .isEqualTo(OrderStatus.PARTIALLY_FILLED);
        assertThat(jobRepository.findById(fixture.orderId()).orElseThrow().getStatus())
                .isEqualTo(ReconciliationJobStatus.IDLE);
    }

    @Test
    void notFoundDefersWithoutIncrementingFailureCountOrCreatingHardBackoff() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now, null);
        ClaimedReconciliationJob claim = onlyClaim(now);

        assertThat(failureService.deferNotFound(claim, now))
                .isEqualTo(new FencedReconciliationFailureResult.NotFoundDeferred(now.plusSeconds(2)));
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(job.getConsecutiveFailureCount()).isZero();
        assertThat(job.getNextAttemptAt()).isEqualTo(now.plusSeconds(2));
        assertThat(job.getBackoffUntil()).isNull();
        assertThat(job.getLastErrorCode()).isEqualTo("NOT_FOUND");
    }

    @Test
    void staleRetryAndSuspendCannotChangeCurrentClaimOrFailureMetadata() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now, null);
        ClaimedReconciliationJob oldClaim = onlyClaim(now);
        UUID currentToken = UUID.randomUUID();
        jdbc.update("update order_reconciliation_jobs set claim_token = ? where order_id = ?",
                currentToken, fixture.orderId());
        var before = jdbc.queryForMap("select status, claim_token, consecutive_failure_count, last_error_code, " +
                "next_attempt_at, backoff_until, suspend_reason from order_reconciliation_jobs where order_id = ?",
                fixture.orderId());

        assertThat(failureService.retry(oldClaim, "TRANSPORT_FAILURE", false, now.plusSeconds(1)))
                .isEqualTo(new FencedReconciliationFailureResult.StaleClaim(fixture.orderId()));
        assertThat(failureService.suspend(oldClaim, "UNSUPPORTED_CORRECTION", now.plusSeconds(2)))
                .isEqualTo(new FencedReconciliationFailureResult.StaleClaim(fixture.orderId()));
        assertThat(jdbc.queryForMap("select status, claim_token, consecutive_failure_count, last_error_code, " +
                "next_attempt_at, backoff_until, suspend_reason from order_reconciliation_jobs where order_id = ?",
                fixture.orderId())).isEqualTo(before);
    }

    @Test
    void expiredLeaseIsRecoveredThenOldTokenCannotApplyOrRetryAfterReclaim() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("RUNNING", OrderStatus.SUBMITTED, 0, 0, null, null,
                now.plusSeconds(60), null);
        UUID oldToken = jdbc.queryForObject("select claim_token from order_reconciliation_jobs where order_id = ?",
                UUID.class, fixture.orderId());
        long oldGeneration = jdbc.queryForObject(
                "select claim_generation from order_reconciliation_jobs where order_id = ?", Long.class, fixture.orderId());
        jdbc.update("update order_reconciliation_jobs set lease_until = ? where order_id = ?",
                Timestamp.from(now.minusSeconds(1)), fixture.orderId());
        ClaimedReconciliationJob staleClaim = new ClaimedReconciliationJob(
                fixture.orderId(), oldToken, oldGeneration, now.minusSeconds(1));

        assertThat(leaseRecoveryService.recoverExpiredClaims(10, now)).containsExactly(fixture.orderId());
        var recovered = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(recovered.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(recovered.getClaimToken()).isNull();
        assertThat(recovered.getLeaseUntil()).isNull();
        assertThat(recovered.getNextAttemptAt()).isEqualTo(now);
        assertThat(recovered.getLastErrorCode()).isEqualTo("CLAIM_LEASE_EXPIRED");
        assertThat(recovered.getConsecutiveFailureCount()).isZero();
        assertThat(recovered.getLastCompletedAt()).isNull();

        ClaimedReconciliationJob replacement = onlyClaim(now);
        assertThat(replacement.claimToken()).isNotEqualTo(oldToken);
        assertThat(applyService.applySnapshot(staleClaim,
                snapshot(fixture, "005930", 3, 210_000, "70000", 7, null, BrokerCancellationState.UNKNOWN),
                now.plusSeconds(1))).isInstanceOf(OrderReconciliationApplyResult.StaleClaim.class);
        assertThat(failureService.retry(staleClaim, "TRANSPORT_FAILURE", false, now.plusSeconds(2)))
                .isEqualTo(new FencedReconciliationFailureResult.StaleClaim(fixture.orderId()));
        var current = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(current.getStatus()).isEqualTo(ReconciliationJobStatus.RUNNING);
        assertThat(current.getClaimToken()).isEqualTo(replacement.claimToken());
        assertThat(current.getConsecutiveFailureCount()).isZero();
        assertThat(orderRepository.findById(fixture.orderId()).orElseThrow().getStateVersion()).isZero();
    }

    @Test
    void futureLeaseIsNotRecoveredAndConcurrentRecoveryReturnsOneJobOnly() throws Exception {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture future = fixture("RUNNING", OrderStatus.SUBMITTED, 0, 0, null, null,
                now.plusSeconds(60), null);
        Fixture expired = fixture("RUNNING", OrderStatus.SUBMITTED, 0, 0, null, null,
                now.plusSeconds(60), null);
        jdbc.update("update order_reconciliation_jobs set lease_until = ? where order_id = ?",
                Timestamp.from(now.minusSeconds(1)), expired.orderId());

        List<List<Long>> results = raceRecovery(2, 1, now);
        List<Long> recovered = results.stream().flatMap(List::stream).toList();
        assertThat(recovered).containsExactly(expired.orderId());
        assertThat(jdbc.queryForObject("select status from order_reconciliation_jobs where order_id = ?",
                String.class, future.orderId())).isEqualTo("RUNNING");
        assertThat(jdbc.queryForObject("select status from order_reconciliation_jobs where order_id = ?",
                String.class, expired.orderId())).isEqualTo("PENDING");
    }

    @Test
    void currentClaimAppliesSnapshotAndCompletesJobWithoutFinalizingTerminalOrder() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(1), null);
        ClaimedReconciliationJob claim = onlyClaim(now);
        jdbc.update("update order_reconciliation_jobs set consecutive_failure_count = 3, " +
                        "last_error_code = 'OLD_TRANSPORT_FAILURE' where order_id = ?",
                fixture.orderId());

        var result = applyService.applySnapshot(claim,
                snapshot(fixture, "005930", 3, 210_000, "70000.0", 7, null, BrokerCancellationState.UNKNOWN),
                now.plusSeconds(1));

        assertThat(result).isInstanceOf(OrderReconciliationApplyResult.Applied.class);
        var order = orderRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(order.getStatus()).isEqualTo(OrderStatus.PARTIALLY_FILLED);
        assertThat(order.getFilledQuantity()).isEqualTo(3L);
        assertThat(order.getBrokerRemainingQuantity()).isEqualTo(7L);
        assertThat(order.getStateVersion()).isEqualTo(1L);
        assertThat(order.getLastReconciledAt()).isEqualTo(now.plusSeconds(1));
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.IDLE);
        assertThat(job.getConsecutiveFailureCount()).isZero();
        assertThat(job.getLastErrorCode()).isNull();
        assertThat(job.getClaimToken()).isNull();
        assertThat(job.getLeaseUntil()).isNull();
    }

    @Test
    void nullSnapshotCancelFactPreservesPersistedCancellationQuantity() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.PARTIALLY_FILLED, 3, 210_000, 7L, 0L,
                now.minusSeconds(1), null);
        ClaimedReconciliationJob claim = onlyClaim(now);

        var result = applyService.applySnapshot(claim,
                snapshot(fixture, "005930", 3, 210_000, "70000.00", 0, null, BrokerCancellationState.CANCELED),
                now.plusSeconds(1));

        assertThat(result).isInstanceOf(OrderReconciliationApplyResult.Applied.class);
        var order = orderRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(order.getStatus()).isEqualTo(OrderStatus.CANCELED);
        assertThat(order.getBrokerCanceledQuantity()).isEqualTo(7L);
        assertThat(order.getFinalizedAt()).isNull();
        assertThat(order.getFinalizationReason()).isNull();
    }

    @Test
    void fullFillDoesNotFinalizeAndReapplyingSameFactsDoesNotIncrementVersion() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(1), null);
        BrokerOrderSnapshot snapshot = snapshot(fixture, "005930", 10, 700_000, "70000.00", 0, 0L,
                BrokerCancellationState.NOT_CANCELED);
        ClaimedReconciliationJob firstClaim = onlyClaim(now);
        applyService.applySnapshot(firstClaim, snapshot, now.plusSeconds(1));

        var filled = orderRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(filled.getStatus()).isEqualTo(OrderStatus.FILLED);
        assertThat(filled.getFinalizedAt()).isNull();
        assertThat(filled.getFinalizationReason()).isNull();
        assertThat(filled.getStateVersion()).isEqualTo(1L);

        TransactionTemplate tx = new TransactionTemplate(transactionManager);
        tx.executeWithoutResult(status -> {
            var job = jobRepository.findByOrderIdForUpdate(fixture.orderId()).orElseThrow();
            job.trigger(com.ssafy._dollars.domain.order.entity.ReconciliationTriggerReason.HTTP_SUBMITTED,
                    now.plusSeconds(2));
        });
        ClaimedReconciliationJob secondClaim = onlyClaim(now.plusSeconds(3));
        var second = applyService.applySnapshot(secondClaim, snapshot, now.plusSeconds(4));
        assertThat(second).isInstanceOf(OrderReconciliationApplyResult.Applied.class)
                .extracting(value -> ((OrderReconciliationApplyResult.Applied) value).userVisibleChange())
                .isEqualTo(false);
        assertThat(orderRepository.findById(fixture.orderId()).orElseThrow().getStateVersion()).isEqualTo(1L);
    }

    @Test
    void firstFilledAndCanceledObservationsScheduleDelayedFinalProbes() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture filledFixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null,
                now.minusSeconds(1), null);
        setTriggerReason(filledFixture, ReconciliationTriggerReason.HTTP_SUBMITTED);
        var filledClaim = onlyClaim(now);
        applyService.applySnapshot(filledClaim,
                snapshot(filledFixture, "005930", 10, 700_000, "70000", 0, 0L,
                        BrokerCancellationState.NOT_CANCELED), now.plusSeconds(1));

        var filled = orderRepository.findById(filledFixture.orderId()).orElseThrow();
        var filledJob = jobRepository.findById(filledFixture.orderId()).orElseThrow();
        assertThat(filled.getStatus()).isEqualTo(OrderStatus.FILLED);
        assertThat(filled.getFinalizedAt()).isNull();
        assertThat(filledJob.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(filledJob.getLastTriggerReason()).isEqualTo("FINAL_PROBE");
        assertThat(filledJob.getNextAttemptAt()).isEqualTo(now.plusSeconds(6));

        Fixture canceledFixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null,
                now.minusSeconds(1), null);
        setTriggerReason(canceledFixture, ReconciliationTriggerReason.HTTP_SUBMITTED);
        var canceledClaim = onlyClaim(now);
        applyService.applySnapshot(canceledClaim,
                snapshot(canceledFixture, "005930", 3, 210_000, "70000", 0, 7L,
                        BrokerCancellationState.CANCELED), now.plusSeconds(1));
        var canceled = orderRepository.findById(canceledFixture.orderId()).orElseThrow();
        var canceledJob = jobRepository.findById(canceledFixture.orderId()).orElseThrow();
        assertThat(canceled.getStatus()).isEqualTo(OrderStatus.CANCELED);
        assertThat(canceled.getFinalizedAt()).isNull();
        assertThat(canceledJob.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(canceledJob.getLastTriggerReason()).isEqualTo("FINAL_PROBE");
        assertThat(canceledJob.getNextAttemptAt()).isEqualTo(now.plusSeconds(6));
    }

    @Test
    void identicalFinalProbeFinalizesFilledAndCanceledWithoutChangingUserVersion() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture filledFixture = fixture("PENDING", OrderStatus.FILLED, 10, 700_000, 0L, 0L,
                now.minusSeconds(1), null);
        setTriggerReason(filledFixture, ReconciliationTriggerReason.FINAL_PROBE);
        long filledVersion = orderRepository.findById(filledFixture.orderId()).orElseThrow().getStateVersion();
        var filledClaim = onlyClaim(now);
        applyService.applySnapshot(filledClaim,
                snapshot(filledFixture, "005930", 10, 700_000, "70000.00", 0, 0L,
                        BrokerCancellationState.NOT_CANCELED), now.plusSeconds(1));
        var filled = orderRepository.findById(filledFixture.orderId()).orElseThrow();
        var filledJob = jobRepository.findById(filledFixture.orderId()).orElseThrow();
        assertThat(filled.getFinalizationReason()).isEqualTo(
                com.ssafy._dollars.domain.order.entity.OrderFinalizationReason.BROKER_SNAPSHOT_STABLE);
        assertThat(filled.getFinalizedAt()).isEqualTo(now.plusSeconds(1));
        assertThat(filled.getStateVersion()).isEqualTo(filledVersion);
        assertThat(filledJob.getStatus()).isEqualTo(ReconciliationJobStatus.IDLE);
        assertThat(filledJob.getNextAttemptAt()).isNull();
        Instant stableFinalizedAt = filled.getFinalizedAt();
        assertThat(filled.finalizeStableBrokerSnapshot(now.plusSeconds(10))).isFalse();
        assertThat(filled.getFinalizedAt()).isEqualTo(stableFinalizedAt);

        Fixture canceledFixture = fixture("PENDING", OrderStatus.CANCELED, 3, 210_000, 7L, 0L,
                now.minusSeconds(1), null);
        setTriggerReason(canceledFixture, ReconciliationTriggerReason.FINAL_PROBE);
        var canceledClaim = onlyClaim(now);
        applyService.applySnapshot(canceledClaim,
                snapshot(canceledFixture, "005930", 3, 210_000, "70000.00", 0, 7L,
                        BrokerCancellationState.CANCELED), now.plusSeconds(1));
        var canceled = orderRepository.findById(canceledFixture.orderId()).orElseThrow();
        assertThat(canceled.getFinalizationReason()).isEqualTo(
                com.ssafy._dollars.domain.order.entity.OrderFinalizationReason.BROKER_SNAPSHOT_STABLE);
        assertThat(canceled.getFinalizedAt()).isEqualTo(now.plusSeconds(1));
    }

    @Test
    void finalProbeProgressionRestartsStabilityWindowAndDirtyFinalProbeCannotFinalize() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture progressed = fixture("PENDING", OrderStatus.CANCELED, 0, 0, null, 0L,
                now.minusSeconds(1), null);
        setTriggerReason(progressed, ReconciliationTriggerReason.FINAL_PROBE);
        var progressionClaim = onlyClaim(now);
        applyService.applySnapshot(progressionClaim,
                snapshot(progressed, "005930", 3, 210_000, "70000", 0, 7L,
                        BrokerCancellationState.CANCELED), now.plusSeconds(1));
        var progressedOrder = orderRepository.findById(progressed.orderId()).orElseThrow();
        var progressedJob = jobRepository.findById(progressed.orderId()).orElseThrow();
        assertThat(progressedOrder.getStatus()).isEqualTo(OrderStatus.CANCELED);
        assertThat(progressedOrder.getFilledQuantity()).isEqualTo(3L);
        assertThat(progressedOrder.getStateVersion()).isEqualTo(1L);
        assertThat(progressedOrder.getFinalizedAt()).isNull();
        assertThat(progressedJob.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(progressedJob.getLastTriggerReason()).isEqualTo("FINAL_PROBE");
        assertThat(progressedJob.getNextAttemptAt()).isEqualTo(now.plusSeconds(6));

        Fixture dirty = fixture("PENDING", OrderStatus.FILLED, 10, 700_000, 0L, 0L,
                now.minusSeconds(1), null);
        setTriggerReason(dirty, ReconciliationTriggerReason.FINAL_PROBE);
        var dirtyClaim = onlyClaim(now);
        TransactionTemplate tx = new TransactionTemplate(transactionManager);
        tx.executeWithoutResult(status -> jobRepository.findByOrderIdForUpdate(dirty.orderId()).orElseThrow()
                .trigger(ReconciliationTriggerReason.HTTP_UNKNOWN, now.plusMillis(1)));
        applyService.applySnapshot(dirtyClaim,
                snapshot(dirty, "005930", 10, 700_000, "70000.0", 0, 0L,
                        BrokerCancellationState.NOT_CANCELED), now.plusSeconds(1));
        var dirtyOrder = orderRepository.findById(dirty.orderId()).orElseThrow();
        var dirtyJob = jobRepository.findById(dirty.orderId()).orElseThrow();
        assertThat(dirtyOrder.getFinalizedAt()).isNull();
        assertThat(dirtyJob.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(dirtyJob.getDirty()).isFalse();
        assertThat(dirtyJob.getLastTriggerReason()).isEqualTo("HTTP_UNKNOWN");
        assertThat(dirtyJob.getNextAttemptAt()).isEqualTo(now.plusSeconds(1));
    }

    @Test
    void settleProbeProgressionAndBoundedNoProgressCycleAreDurable() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture progressed = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null,
                now.minusSeconds(1), null);
        setTriggerReason(progressed, ReconciliationTriggerReason.SETTLE_PROBE);
        var progressClaim = onlyClaim(now);
        applyService.applySnapshot(progressClaim,
                snapshot(progressed, "005930", 3, 210_000, "70000", 7, null,
                        BrokerCancellationState.UNKNOWN), now.plusSeconds(1));
        var progressJob = jobRepository.findById(progressed.orderId()).orElseThrow();
        assertThat(progressJob.getSettleProbeCount()).isZero();
        assertThat(progressJob.getStatus()).isEqualTo(ReconciliationJobStatus.IDLE);

        Fixture noProgress = fixture("PENDING", OrderStatus.PARTIALLY_FILLED, 3, 210_000, null, 7L,
                now.minusSeconds(1), null);
        setTriggerReason(noProgress, ReconciliationTriggerReason.SETTLE_PROBE);
        var noProgressClaim = onlyClaim(now);
        BrokerOrderSnapshot same = snapshot(noProgress, "005930", 3, 210_000, "70000.00", 7, null,
                BrokerCancellationState.UNKNOWN);
        applyService.applySnapshot(noProgressClaim, same, now.plusSeconds(1));
        var firstNoProgressJob = jobRepository.findById(noProgress.orderId()).orElseThrow();
        assertThat(firstNoProgressJob.getSettleProbeCount()).isEqualTo(1);
        assertThat(firstNoProgressJob.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(firstNoProgressJob.getLastTriggerReason()).isEqualTo("SETTLE_PROBE");
        assertThat(firstNoProgressJob.getNextAttemptAt()).isEqualTo(now.plusSeconds(3));

        var secondClaim = onlyClaim(now.plusSeconds(3));
        assertThat(secondClaim.claimedTriggerReason()).isEqualTo("SETTLE_PROBE");
        applyService.applySnapshot(secondClaim, same, now.plusSeconds(4));
        var completedJob = jobRepository.findById(noProgress.orderId()).orElseThrow();
        assertThat(completedJob.getSettleProbeCount()).isZero();
        assertThat(completedJob.getStatus()).isEqualTo(ReconciliationJobStatus.IDLE);
    }

    @Test
    void settleProgressionResetsOldCycleBeforeDirtyFollowupAndNextCycleStartsAtOne() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.PARTIALLY_FILLED, 3, 210_000, null, 7L,
                now.minusSeconds(1), null);
        setTriggerReason(fixture, ReconciliationTriggerReason.SETTLE_PROBE);
        jdbc.update("update order_reconciliation_jobs set settle_probe_count = 1 where order_id = ?",
                fixture.orderId());
        ClaimedReconciliationJob claim = onlyClaim(now);

        new TransactionTemplate(transactionManager).executeWithoutResult(status ->
                jobRepository.findByOrderIdForUpdate(fixture.orderId()).orElseThrow()
                        .trigger(ReconciliationTriggerReason.SETTLE_PROBE, now.plusMillis(1)));

        BrokerOrderSnapshot progressed = snapshot(fixture, "005930", 5, 350_000, "70000", 5, null,
                BrokerCancellationState.UNKNOWN);
        Instant appliedAt = now.plusSeconds(1);
        applyService.applySnapshot(claim, progressed, appliedAt);

        var afterDirtyCompletion = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(afterDirtyCompletion.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(afterDirtyCompletion.getDirty()).isFalse();
        assertThat(afterDirtyCompletion.getSettleProbeCount()).isZero();
        assertThat(afterDirtyCompletion.getNextAttemptAt()).isEqualTo(appliedAt);

        ClaimedReconciliationJob nextSettleClaim = onlyClaim(appliedAt);
        assertThat(nextSettleClaim.claimedTriggerReason()).isEqualTo("SETTLE_PROBE");
        applyService.applySnapshot(nextSettleClaim, progressed, appliedAt.plusSeconds(1));
        var afterNewSettleCycle = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(afterNewSettleCycle.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(afterNewSettleCycle.getSettleProbeCount()).isEqualTo(1);
        assertThat(afterNewSettleCycle.getLastTriggerReason()).isEqualTo("SETTLE_PROBE");
    }

    @Test
    void settleProbeTransportFailureDoesNotAdvanceSettleCounter() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now, null);
        setTriggerReason(fixture, ReconciliationTriggerReason.SETTLE_PROBE);
        ClaimedReconciliationJob claim = onlyClaim(now);
        failureService.retry(claim, "TRANSPORT_FAILURE", false, now.plusSeconds(1));
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getSettleProbeCount()).isZero();
        assertThat(job.getLastTriggerReason()).isEqualTo("SETTLE_PROBE");
    }

    @Test
    void settleProbeExhaustionOnTerminalOrderSchedulesFinalProbe() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.FILLED, 10, 700_000, 0L, 0L,
                now.minusSeconds(1), null);
        setTriggerReason(fixture, ReconciliationTriggerReason.SETTLE_PROBE);
        jdbc.update("update order_reconciliation_jobs set settle_probe_count = 1 where order_id = ?",
                fixture.orderId());
        ClaimedReconciliationJob claim = onlyClaim(now);
        applyService.applySnapshot(claim,
                snapshot(fixture, "005930", 10, 700_000, "70000.0", 0, 0L,
                        BrokerCancellationState.NOT_CANCELED), now.plusSeconds(1));
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        var order = orderRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getSettleProbeCount()).isZero();
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(job.getLastTriggerReason()).isEqualTo("FINAL_PROBE");
        assertThat(job.getNextAttemptAt()).isEqualTo(now.plusSeconds(6));
        assertThat(order.getFinalizedAt()).isNull();
    }

    @Test
    void finalProbeNotFoundAndRetryKeepFinalProbeObligationReason() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture retryFixture = fixture("PENDING", OrderStatus.FILLED, 10, 700_000, 0L, 0L,
                now, null);
        setTriggerReason(retryFixture, ReconciliationTriggerReason.FINAL_PROBE);
        ClaimedReconciliationJob retryClaim = onlyClaim(now);
        new TransactionTemplate(transactionManager).executeWithoutResult(status ->
                jobRepository.findByOrderIdForUpdate(retryFixture.orderId()).orElseThrow()
                        .trigger(ReconciliationTriggerReason.HTTP_UNKNOWN, now.plusMillis(1)));
        failureService.retry(retryClaim, "TRANSPORT_FAILURE", false, now.plusSeconds(1));
        var retryJob = jobRepository.findById(retryFixture.orderId()).orElseThrow();
        assertThat(retryJob.getLastTriggerReason()).isEqualTo("FINAL_PROBE");
        assertThat(retryJob.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(orderRepository.findById(retryFixture.orderId()).orElseThrow().getFinalizedAt()).isNull();

        Fixture notFoundFixture = fixture("PENDING", OrderStatus.CANCELED, 3, 210_000, 7L, 0L,
                now, null);
        setTriggerReason(notFoundFixture, ReconciliationTriggerReason.FINAL_PROBE);
        ClaimedReconciliationJob notFoundClaim = onlyClaim(now);
        new TransactionTemplate(transactionManager).executeWithoutResult(status ->
                jobRepository.findByOrderIdForUpdate(notFoundFixture.orderId()).orElseThrow()
                        .trigger(ReconciliationTriggerReason.HTTP_SUBMITTED, now.plusMillis(1)));
        failureService.deferNotFound(notFoundClaim, now.plusSeconds(1));
        var notFoundJob = jobRepository.findById(notFoundFixture.orderId()).orElseThrow();
        assertThat(notFoundJob.getLastTriggerReason()).isEqualTo("FINAL_PROBE");
        assertThat(notFoundJob.getConsecutiveFailureCount()).isZero();
        assertThat(notFoundJob.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(orderRepository.findById(notFoundFixture.orderId()).orElseThrow().getFinalizedAt()).isNull();
    }

    @Test
    void claimReasonIsAnImmutableSnapshotWhenAConcurrentTriggerMarksDirty() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now, null);
        setTriggerReason(fixture, ReconciliationTriggerReason.FINAL_PROBE);
        ClaimedReconciliationJob claim = onlyClaim(now);
        new TransactionTemplate(transactionManager).executeWithoutResult(status ->
                jobRepository.findByOrderIdForUpdate(fixture.orderId()).orElseThrow()
                        .trigger(ReconciliationTriggerReason.HTTP_UNKNOWN, now.plusMillis(1)));
        assertThat(claim.claimedTriggerReason()).isEqualTo("FINAL_PROBE");
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getLastTriggerReason()).isEqualTo("HTTP_UNKNOWN");
        assertThat(job.getDirty()).isTrue();
        assertThat(job.getClaimToken()).isEqualTo(claim.claimToken());
        assertThat(job.getClaimGeneration()).isEqualTo(claim.claimGeneration());
        assertThat(job.getLeaseUntil()).isEqualTo(claim.leaseUntil());
    }

    @Test
    void repairScannerRestoresActiveAndTerminalObligationsAndSkipsUnsafeRows() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture submitted = fixture("IDLE", OrderStatus.SUBMITTED, 0, 0, null, null, null, null);
        Fixture partial = fixture("IDLE", OrderStatus.PARTIALLY_FILLED, 3, 210_000, null, 7L,
                null, null);
        Fixture unknown = fixture("IDLE", OrderStatus.UNKNOWN, 0, 0, null, null, null, null);
        Fixture missingId = fixture("IDLE", OrderStatus.UNKNOWN, 0, 0, null, null, null, null);
        jdbc.update("update orders set external_order_id = null where order_id = ?", missingId.orderId());
        Fixture filled = fixture("IDLE", OrderStatus.FILLED, 10, 700_000, 0L, 0L, null, null);
        jdbc.update("update orders set last_reconciled_at = ? where order_id = ?",
                Timestamp.from(now.minusSeconds(2)), filled.orderId());
        Fixture canceled = fixture("IDLE", OrderStatus.CANCELED, 3, 210_000, 7L, 0L, null, null);
        Fixture finalized = fixture("IDLE", OrderStatus.FILLED, 10, 700_000, 0L, 0L, null, null);
        jdbc.update("update orders set finalized_at = ?, finalization_reason = 'BROKER_SNAPSHOT_STABLE' " +
                        "where order_id = ?", Timestamp.from(now.minusSeconds(20)), finalized.orderId());
        Fixture suspended = fixture("SUSPENDED", OrderStatus.SUBMITTED, 0, 0, null, null, null, null);

        List<Long> repaired = repairService.repairBatch(20, now);
        assertThat(repaired).containsExactlyInAnyOrder(submitted.orderId(), partial.orderId(), unknown.orderId(),
                filled.orderId(), canceled.orderId());
        assertThat(repaired).doesNotContain(missingId.orderId(), finalized.orderId(), suspended.orderId());
        assertJobScheduled(submitted, "REPAIR", now);
        assertJobScheduled(partial, "REPAIR", now);
        assertJobScheduled(unknown, "REPAIR", now);
        assertJobScheduled(filled, "FINAL_PROBE", now.plusSeconds(3));
        assertJobScheduled(canceled, "FINAL_PROBE", now.plusSeconds(5));
        assertThat(jobRepository.findById(finalized.orderId()).orElseThrow().getStatus())
                .isEqualTo(ReconciliationJobStatus.IDLE);
        assertThat(jobRepository.findById(suspended.orderId()).orElseThrow().getStatus())
                .isEqualTo(ReconciliationJobStatus.SUSPENDED);
    }

    @Test
    void concurrentRepairWorkersScheduleOneDurableObligationOnly() throws Exception {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("IDLE", OrderStatus.SUBMITTED, 0, 0, null, null, null, null);
        CountDownLatch ready = new CountDownLatch(2);
        CountDownLatch start = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            List<Future<List<Long>>> futures = new ArrayList<>();
            for (int i = 0; i < 2; i++) {
                futures.add(pool.submit(() -> {
                    ready.countDown();
                    assertThat(start.await(10, java.util.concurrent.TimeUnit.SECONDS)).isTrue();
                    return repairService.repairBatch(1, now);
                }));
            }
            assertThat(ready.await(10, java.util.concurrent.TimeUnit.SECONDS)).isTrue();
            start.countDown();
            List<Long> repaired = new ArrayList<>();
            for (Future<List<Long>> future : futures) {
                repaired.addAll(future.get(20, java.util.concurrent.TimeUnit.SECONDS));
            }
            assertThat(repaired).containsExactly(fixture.orderId());
        } finally {
            pool.shutdownNow();
        }
        assertThat(jdbc.queryForObject("select status from order_reconciliation_jobs where order_id = ?",
                String.class, fixture.orderId())).isEqualTo("PENDING");
        assertThat(jdbc.queryForObject("select trigger_count from order_reconciliation_jobs where order_id = ?",
                Long.class, fixture.orderId())).isEqualTo(1L);
    }

    @Test
    void probeSchedulingRetainsHardBackoffAndRepairReconstructsCrashWindows() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture terminalCrashWindow = fixture("IDLE", OrderStatus.FILLED, 10, 700_000, 0L, 0L, null, null);
        Fixture activeCrashWindow = fixture("IDLE", OrderStatus.SUBMITTED, 0, 0, null, null, null, null);
        Fixture backedOff = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null,
                now.minusSeconds(1), null);
        ClaimedReconciliationJob claim = onlyClaim(now);
        jdbc.update("update order_reconciliation_jobs set backoff_until = ? where order_id = ?",
                Timestamp.from(now.plusSeconds(30)), backedOff.orderId());
        applyService.applySnapshot(claim,
                snapshot(backedOff, "005930", 10, 700_000, "70000", 0, 0L,
                        BrokerCancellationState.NOT_CANCELED), now.plusSeconds(1));
        var backedOffJob = jobRepository.findById(backedOff.orderId()).orElseThrow();
        assertThat(backedOffJob.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(backedOffJob.getLastTriggerReason()).isEqualTo("FINAL_PROBE");
        assertThat(backedOffJob.getBackoffUntil()).isEqualTo(now.plusSeconds(30));
        assertThat(claimService.claimDue(1, now.plusSeconds(10))).isEmpty();

        List<Long> repaired = repairService.repairBatch(10, now);
        assertThat(repaired).containsExactlyInAnyOrder(terminalCrashWindow.orderId(), activeCrashWindow.orderId());
        assertJobScheduled(terminalCrashWindow, "FINAL_PROBE", now.plusSeconds(5));
        assertJobScheduled(activeCrashWindow, "REPAIR", now);
    }

    @Test
    void staleClaimCannotApplyValidOrDiscrepantSnapshotOrChangeJobEvidence() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(1), null);
        ClaimedReconciliationJob claim = onlyClaim(now);
        UUID replacementToken = UUID.randomUUID();
        jdbc.update("update order_reconciliation_jobs set claim_token = ?, claim_generation = claim_generation + 1 " +
                "where order_id = ?", replacementToken, fixture.orderId());

        var result = applyService.applySnapshot(claim,
                snapshot(fixture, "000660", 3, 210_000, "70000", 7, null, BrokerCancellationState.UNKNOWN),
                now.plusSeconds(1));

        assertThat(result).isInstanceOf(OrderReconciliationApplyResult.StaleClaim.class);
        assertThat(applyService.applySnapshot(claim,
                withOriginalOrderId(snapshot(fixture, "005930", 3, 210_000, "70000", 7, null,
                        BrokerCancellationState.UNKNOWN)), now.plusSeconds(2)))
                .isInstanceOf(OrderReconciliationApplyResult.StaleClaim.class);
        var order = orderRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(order.getStatus()).isEqualTo(OrderStatus.SUBMITTED);
        assertThat(order.getStateVersion()).isZero();
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.RUNNING);
        assertThat(job.getClaimToken()).isEqualTo(replacementToken);
        assertThat(job.getLastDiscrepancyCode()).isNull();
    }

    @Test
    void currentClaimSuspendsUnsupportedCorrectionWithoutChangingOrder() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(1), null);
        ClaimedReconciliationJob claim = onlyClaim(now);

        var result = applyService.applySnapshot(claim,
                withOriginalOrderId(snapshot(fixture, "005930", 3, 210_000, "70000", 7, null,
                        BrokerCancellationState.UNKNOWN)), now.plusSeconds(1));

        assertThat(result).isInstanceOf(OrderReconciliationApplyResult.SuspendedUnsupported.class)
                .extracting(value -> ((OrderReconciliationApplyResult.SuspendedUnsupported) value).code())
                .isEqualTo("UNSUPPORTED_CORRECTION");
        assertThat(orderRepository.findById(fixture.orderId()).orElseThrow().getStatus())
                .isEqualTo(OrderStatus.SUBMITTED);
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.SUSPENDED);
        assertThat(job.getClaimToken()).isNull();
        assertThat(job.getSuspendReason()).isEqualTo("UNSUPPORTED_CORRECTION");
    }

    @Test
    void currentClaimDiscrepancySuspendsJobAndLeavesOrderUntouched() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture fixture = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(1), null);
        ClaimedReconciliationJob claim = onlyClaim(now);
        jdbc.update("update order_reconciliation_jobs set consecutive_failure_count = 2, " +
                "last_error_code = 'OLD_TRANSPORT_FAILURE' where order_id = ?", fixture.orderId());
        var result = applyService.applySnapshot(claim,
                snapshot(fixture, "000660", 3, 210_000, "70000", 7, null, BrokerCancellationState.UNKNOWN),
                now.plusSeconds(1));

        assertThat(result).isInstanceOf(OrderReconciliationApplyResult.SuspendedDiscrepancy.class);
        var order = orderRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(order.getStatus()).isEqualTo(OrderStatus.SUBMITTED);
        assertThat(order.getStateVersion()).isZero();
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.SUSPENDED);
        assertThat(job.getClaimToken()).isNull();
        assertThat(job.getConsecutiveFailureCount()).isZero();
        assertThat(job.getLastErrorCode()).isNull();
        assertThat(job.getLastDiscrepancyCode()).isEqualTo("SYMBOL_MISMATCH");
        JsonNode evidence = job.getLastDiscrepancySnapshot();
        assertThat(evidence).isNotNull();
        assertThat(evidence.isObject()).isTrue();
        assertThat(evidence.path("code").asText()).isEqualTo("SYMBOL_MISMATCH");
        assertThat(evidence.path("field").asText()).isEqualTo("symbol");
    }

    @Test
    void oldClaimAfterJobWasClearedIsStaleAndDirtyCompletionKeepsFollowupObligation() {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        Fixture cleared = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(1), null);
        ClaimedReconciliationJob oldClaim = onlyClaim(now);
        jdbc.update("update order_reconciliation_jobs set status='IDLE', dirty=false, claim_token=null, " +
                "lease_until=null where order_id = ?", cleared.orderId());
        assertThat(applyService.applySnapshot(oldClaim,
                snapshot(cleared, "005930", 3, 210_000, "70000", 7, null, BrokerCancellationState.UNKNOWN),
                now.plusSeconds(1))).isInstanceOf(OrderReconciliationApplyResult.StaleClaim.class);

        Fixture dirty = fixture("PENDING", OrderStatus.SUBMITTED, 0, 0, null, null, now.minusSeconds(1), null);
        ClaimedReconciliationJob dirtyClaim = onlyClaim(now);
        TransactionTemplate tx = new TransactionTemplate(transactionManager);
        tx.executeWithoutResult(status -> jobRepository.findByOrderIdForUpdate(dirty.orderId()).orElseThrow()
                .trigger(com.ssafy._dollars.domain.order.entity.ReconciliationTriggerReason.HTTP_UNKNOWN,
                        now.plusMillis(1)));
        var result = applyService.applySnapshot(dirtyClaim,
                snapshot(dirty, "005930", 3, 210_000, "70000", 7, null, BrokerCancellationState.UNKNOWN),
                now.plusSeconds(1));
        assertThat(result).isInstanceOf(OrderReconciliationApplyResult.Applied.class);
        var job = jobRepository.findById(dirty.orderId()).orElseThrow();
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(job.getDirty()).isFalse();
        assertThat(job.getClaimToken()).isNull();
        assertThat(job.getNextAttemptAt()).isEqualTo(now.plusSeconds(1));
    }

    private ClaimedReconciliationJob onlyClaim(Instant now) {
        return claimService.claimDue(10, now).stream().findFirst().orElseThrow();
    }

    private void setTriggerReason(Fixture fixture, ReconciliationTriggerReason reason) {
        jdbc.update("update order_reconciliation_jobs set last_trigger_reason = ? where order_id = ?",
                reason.name(), fixture.orderId());
    }

    private void assertJobScheduled(Fixture fixture, String reason, Instant dueAt) {
        var job = jobRepository.findById(fixture.orderId()).orElseThrow();
        assertThat(job.getStatus()).isEqualTo(ReconciliationJobStatus.PENDING);
        assertThat(job.getLastTriggerReason()).isEqualTo(reason);
        assertThat(job.getNextAttemptAt()).isEqualTo(dueAt);
        assertThat(job.getDirty()).isFalse();
        assertThat(job.getClaimToken()).isNull();
        assertThat(job.getLeaseUntil()).isNull();
    }

    private List<List<ClaimedReconciliationJob>> raceClaims(int threads, int batchSize, Instant now) throws Exception {
        CountDownLatch ready = new CountDownLatch(threads);
        CountDownLatch start = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        try {
            List<Future<List<ClaimedReconciliationJob>>> futures = new ArrayList<>();
            for (int i = 0; i < threads; i++) {
                futures.add(pool.submit(() -> {
                    ready.countDown();
                    assertThat(start.await(10, java.util.concurrent.TimeUnit.SECONDS)).isTrue();
                    return claimService.claimDue(batchSize, now);
                }));
            }
            assertThat(ready.await(10, java.util.concurrent.TimeUnit.SECONDS)).isTrue();
            start.countDown();
            List<List<ClaimedReconciliationJob>> results = new ArrayList<>();
            for (Future<List<ClaimedReconciliationJob>> future : futures) {
                results.add(future.get(20, java.util.concurrent.TimeUnit.SECONDS));
            }
            return results;
        } finally {
            pool.shutdownNow();
        }
    }

    private List<List<Long>> raceRecovery(int threads, int batchSize, Instant now) throws Exception {
        CountDownLatch ready = new CountDownLatch(threads);
        CountDownLatch start = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        try {
            List<Future<List<Long>>> futures = new ArrayList<>();
            for (int i = 0; i < threads; i++) {
                futures.add(pool.submit(() -> {
                    ready.countDown();
                    assertThat(start.await(10, java.util.concurrent.TimeUnit.SECONDS)).isTrue();
                    return leaseRecoveryService.recoverExpiredClaims(batchSize, now);
                }));
            }
            assertThat(ready.await(10, java.util.concurrent.TimeUnit.SECONDS)).isTrue();
            start.countDown();
            List<List<Long>> results = new ArrayList<>();
            for (Future<List<Long>> future : futures) {
                results.add(future.get(20, java.util.concurrent.TimeUnit.SECONDS));
            }
            return results;
        } finally {
            pool.shutdownNow();
        }
    }

    private Fixture fixture(
            String jobStatus,
            OrderStatus orderStatus,
            long filled,
            long notional,
            Long canceled,
            Long remaining,
            Instant nextAttempt,
            Instant backoff
    ) {
        Instant now = clock.instant().truncatedTo(java.time.temporal.ChronoUnit.MICROS);
        LocalDateTime legacyNow = LocalDateTime.ofInstant(now, ZoneOffset.UTC).withNano(0);
        String suffix = UUID.randomUUID().toString();
        String approvalId = "reconcile-" + suffix;
        String executionId = UUID.randomUUID().toString();
        Long userId = jdbc.queryForObject(
                "insert into users(provider, provider_user_id, user_name, role, created_at, updated_at) " +
                        "values ('GOOGLE', ?, 'Reconciliation test', 'USER', ?, ?) returning user_id",
                Long.class, suffix, legacyNow, legacyNow);
        Long chatId = jdbc.queryForObject(
                "insert into chats(user_id, chat_title, created_at, updated_at, is_deleted) " +
                        "values (?, 'Reconciliation test', ?, ?, false) returning chat_id",
                Long.class, userId, legacyNow, legacyNow);
        Long messageId = jdbc.queryForObject(
                "insert into messages(chat_id, role, content, created_at, updated_at, is_deleted) " +
                        "values (?, 'ASSISTANT', 'Reconciliation test', ?, ?, false) returning message_id",
                Long.class, chatId, legacyNow, legacyNow);
        Long approvalPk = jdbc.queryForObject(
                "insert into order_approvals(approval_id, user_id, chat_id, message_id, environment, symbol, " +
                        "stock_name, side, quantity, order_type, price, estimated_amount, is_estimate, " +
                        "reference_price, worst_case_amount, is_full_sell, profit_loss, profit_loss_rate, " +
                        "warnings, expires_at, status, created_at, updated_at) " +
                        "values (?, ?, ?, ?, 'DEMO', '005930', 'Test', 'BUY', 10, 'LIMIT', 70000, 700000, " +
                        "false, 70000, null, false, null, null, '[]', ?, 'APPROVED', ?, ?) returning order_approval_id",
                Long.class, approvalId, userId, chatId, messageId, legacyNow.plusDays(1), legacyNow, legacyNow);
        Long executionPk = jdbc.queryForObject(
                "insert into order_executions(execution_id, approval_id, user_id, account_id, environment, " +
                        "broker_code, status, external_order_id, requested_at, submitted_at, created_at, updated_at) " +
                        "values (?, ?, ?, 7, 'demo', 'KIS', 'SUBMITTED', ?, ?, ?, ?, ?) returning order_execution_id",
                Long.class, executionId, approvalId, userId, "KIS-" + suffix.substring(0, 8),
                legacyNow, legacyNow, legacyNow, legacyNow);
        String externalOrderId = jdbc.queryForObject(
                "select external_order_id from order_executions where order_execution_id = ?",
                String.class, executionPk);
        Long orderId = jdbc.queryForObject(
                "insert into orders(order_approval_id, order_execution_id, user_id, account_id, environment, " +
                        "broker_code, trade_date, external_order_id, symbol, stock_name, side, order_type, " +
                        "requested_quantity, requested_price, filled_quantity, filled_notional, " +
                        "average_fill_price, broker_remaining_quantity, broker_canceled_quantity, status, " +
                        "state_version, jpa_version, submitted_at, created_at, updated_at) " +
                        "values (?, ?, ?, 7, 'demo', 'KIS', ?, ?, '005930', 'Test', 'BUY', 'LIMIT', 10, 70000, " +
                        "?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?) returning order_id",
                Long.class, approvalPk, executionPk, userId, java.sql.Date.valueOf(TRADE_DATE), externalOrderId,
                filled, notional, filled == 0 ? null : BigDecimal.valueOf(notional)
                        .divide(BigDecimal.valueOf(filled), 4, java.math.RoundingMode.HALF_UP),
                remaining, canceled, orderStatus.name(), Timestamp.from(now), Timestamp.from(now), Timestamp.from(now));
        UUID initialClaim = "RUNNING".equals(jobStatus) ? UUID.randomUUID() : null;
        Instant initialLease = initialClaim == null ? null : now.plusSeconds(60);
        jdbc.update("insert into order_reconciliation_jobs(order_id, status, dirty, claim_token, claim_generation, " +
                        "lease_until, next_attempt_at, backoff_until, created_at, updated_at) " +
                        "values (?, ?, false, ?, 0, ?, ?, ?, ?, ?)",
                orderId, jobStatus, initialClaim, initialLease == null ? null : Timestamp.from(initialLease),
                nextAttempt == null ? null : Timestamp.from(nextAttempt),
                backoff == null ? null : Timestamp.from(backoff), Timestamp.from(now), Timestamp.from(now));
        Fixture fixture = new Fixture(userId, chatId, messageId, approvalId, executionId, orderId, externalOrderId);
        fixtures.add(fixture);
        return fixture;
    }

    private BrokerOrderSnapshot snapshot(
            Fixture fixture,
            String symbol,
            long filled,
            long notional,
            String average,
            long remaining,
            Long canceled,
            BrokerCancellationState cancellationState
    ) {
        return new BrokerOrderSnapshot("KIS", "demo", 7, fixture.externalOrderId(), null, TRADE_DATE,
                "06010", symbol, com.ssafy._dollars.domain.order.entity.OrderSide.BUY,
                com.ssafy._dollars.domain.order.entity.OrderType.LIMIT, 10L, 70_000L,
                filled, notional, average == null ? null : new BigDecimal(average), remaining,
                canceled, null, cancellationState, "KRX", clock.instant());
    }

    private static BrokerOrderSnapshot withOriginalOrderId(BrokerOrderSnapshot snapshot) {
        return new BrokerOrderSnapshot(snapshot.brokerCode(), snapshot.environment(), snapshot.accountId(),
                snapshot.externalOrderId(), "KIS-ORIGINAL", snapshot.tradeDate(), snapshot.orderBranchCode(),
                snapshot.symbol(), snapshot.side(), snapshot.orderType(), snapshot.orderedQuantity(),
                snapshot.orderedPrice(), snapshot.totalFilledQuantity(), snapshot.totalFilledAmount(),
                snapshot.averageFillPrice(), snapshot.brokerRemainingQuantity(), snapshot.cancelConfirmedQuantity(),
                snapshot.rejectedQuantity(), snapshot.cancellationState(), snapshot.exchangeCode(),
                snapshot.retrievedAt());
    }

    private record Fixture(
            Long userId,
            Long chatId,
            Long messageId,
            String approvalId,
            String executionId,
            Long orderId,
            String externalOrderId
    ) { }
}
