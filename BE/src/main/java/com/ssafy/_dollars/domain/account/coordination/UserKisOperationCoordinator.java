package com.ssafy._dollars.domain.account.coordination;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Duration;
import java.util.Objects;
import java.util.Optional;
import java.util.function.Supplier;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import lombok.extern.slf4j.Slf4j;

/**
 * Coordinates KIS credential operations by user id. The current product invariant is one linked account per user,
 * so account connection and token refresh intentionally share this coordination identity.
 */
@Component
@Slf4j
public class UserKisOperationCoordinator {

    private static final String TRY_LOCK_SQL = "SELECT pg_try_advisory_lock(?)";
    private static final String UNLOCK_SQL = "SELECT pg_advisory_unlock(?)";

    private final UserKisLockConnectionPool connectionPool;
    private final MeterRegistry meterRegistry;
    private final Duration waitDuration;

    @Autowired
    public UserKisOperationCoordinator(
            UserKisLockConnectionPool connectionPool,
            MeterRegistry meterRegistry,
            @Value("${account.coordination.operation-wait-duration:2s}") Duration waitDuration
    ) {
        this.connectionPool = Objects.requireNonNull(connectionPool, "connectionPool must not be null");
        this.meterRegistry = Objects.requireNonNull(meterRegistry, "meterRegistry must not be null");
        if (waitDuration == null || waitDuration.isNegative()) {
            throw new IllegalArgumentException("waitDuration must not be negative");
        }
        this.waitDuration = waitDuration;
    }

    public UserKisOperationCoordinator(UserKisLockConnectionPool connectionPool, MeterRegistry meterRegistry) {
        this(connectionPool, meterRegistry, Duration.ofSeconds(2));
    }

    /**
     * Runs a user operation after waiting for the session-level advisory lock.
     * The existing tryExecute contract remains non-blocking for callers that
     * intentionally want fail-fast contention semantics.
     */
    public <T> Optional<T> execute(Long userId, Supplier<T> operation) {
        long deadline = System.nanoTime() + waitDuration.toNanos();
        while (true) {
            Optional<T> result = tryExecute(userId, operation);
            if (result.isPresent()) {
                return result;
            }
            if (System.nanoTime() >= deadline) {
                return Optional.empty();
            }
            sleepBeforeRetry(deadline);
        }
    }

    private void sleepBeforeRetry(long deadline) {
        long remainingNanos = Math.max(0L, deadline - System.nanoTime());
        long sleepMillis = Math.min(25L, Duration.ofNanos(remainingNanos).toMillis());
        if (sleepMillis <= 0L) {
            return;
        }
        try {
            Thread.sleep(sleepMillis);
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new UserKisCoordinationException(
                    UserKisCoordinationFailureReason.DATABASE_UNAVAILABLE,
                    exception
            );
        }
    }

    public <T> Optional<T> tryExecute(Long userId, Supplier<T> operation) {
        if (userId == null || userId <= 0) {
            throw new IllegalArgumentException("userId must be positive");
        }
        Objects.requireNonNull(operation, "operation must not be null");

        Connection connection = acquireConnection();
        CleanupResult cleanupResult = null;
        try {
            if (!tryLock(connection, userId)) {
                meterRegistry.counter("kis.user_lock.contention").increment();
                log.atDebug().addKeyValue("event", "user_lock_contended").log("User KIS lock contended");
                return Optional.empty();
            }

            meterRegistry.counter("kis.user_lock.acquire").increment();
            log.atDebug().addKeyValue("event", "user_lock_acquired").log("User KIS lock acquired");
            long startedAt = System.nanoTime();
            RuntimeException operationRuntimeException = null;
            Error operationError = null;
            try {
                return Optional.ofNullable(operation.get());
            } catch (RuntimeException exception) {
                operationRuntimeException = exception;
                throw exception;
            } catch (Error error) {
                operationError = error;
                throw error;
            } finally {
                cleanupResult = unlockAndCleanup(connection, userId);
                if (cleanupResult.exception() != null) {
                    if (operationRuntimeException != null) {
                        operationRuntimeException.addSuppressed(cleanupResult.exception());
                    } else if (operationError != null) {
                        operationError.addSuppressed(cleanupResult.exception());
                    }
                }
                Timer.builder("kis.user_lock.held")
                        .register(meterRegistry)
                        .record(Duration.ofNanos(System.nanoTime() - startedAt));
                logCleanupOutcome(cleanupResult.outcome());
            }
        } catch (SQLException exception) {
            throw coordinationUnavailable(UserKisCoordinationFailureReason.DATABASE_UNAVAILABLE, exception);
        } finally {
            closeConnection(connection, cleanupResult);
        }
    }

    private Connection acquireConnection() {
        try {
            return connectionPool.getConnection();
        } catch (SQLException exception) {
            UserKisCoordinationFailureReason reason;
            if (!connectionPool.isHealthy()) {
                reason = UserKisCoordinationFailureReason.POOL_UNHEALTHY;
            } else if (connectionPool.isSaturated()) {
                reason = UserKisCoordinationFailureReason.POOL_EXHAUSTED;
            } else {
                reason = UserKisCoordinationFailureReason.DATABASE_UNAVAILABLE;
            }
            throw coordinationUnavailable(reason, exception);
        }
    }

    private static boolean tryLock(Connection connection, long userId) throws SQLException {
        try (PreparedStatement statement = connection.prepareStatement(TRY_LOCK_SQL)) {
            statement.setLong(1, userId);
            try (ResultSet resultSet = statement.executeQuery()) {
                resultSet.next();
                return resultSet.getBoolean(1);
            }
        }
    }

    private CleanupResult unlockAndCleanup(Connection connection, long userId) {
        final UserKisLockCleanupReason cleanupReason;
        final RuntimeException cleanupException;
        try (PreparedStatement statement = connection.prepareStatement(UNLOCK_SQL)) {
            statement.setLong(1, userId);
            try (ResultSet resultSet = statement.executeQuery()) {
                if (!resultSet.next() || !resultSet.getBoolean(1)) {
                    cleanupReason = UserKisLockCleanupReason.UNLOCK_FALSE;
                    cleanupException = new IllegalStateException("PostgreSQL advisory unlock returned false");
                } else {
                    return new CleanupResult(UserKisLockCleanupOutcome.RELEASED, null);
                }
            }
        } catch (SQLException exception) {
            return evictAfterCleanupFailure(
                    connection,
                    UserKisLockCleanupReason.UNLOCK_EXCEPTION,
                    new IllegalStateException("PostgreSQL advisory unlock failed", exception)
            );
        }
        return evictAfterCleanupFailure(connection, cleanupReason, cleanupException);
    }

    private CleanupResult evictAfterCleanupFailure(
            Connection connection,
            UserKisLockCleanupReason reason,
            RuntimeException cleanupException
    ) {
        log.atError()
                .addKeyValue("event", "user_lock_cleanup_failed")
                .addKeyValue("target", "POSTGRESQL")
                .addKeyValue("reason", reason)
                .addKeyValue("action", "EVICT_SESSION")
                .log("PostgreSQL advisory lock cleanup failed");
        meterRegistry.counter("kis.user_lock.cleanup", "result", "failure", "reason", reason.name()).increment();
        try {
            connectionPool.evict(connection);
            meterRegistry.counter("kis.user_lock.cleanup", "result", "success", "reason", "SESSION_EVICTED")
                    .increment();
            return new CleanupResult(UserKisLockCleanupOutcome.SESSION_EVICTED, cleanupException);
        } catch (RuntimeException evictionException) {
            cleanupException.addSuppressed(evictionException);
            log.atError()
                    .addKeyValue("event", "user_lock_cleanup_failed")
                    .addKeyValue("target", "POSTGRESQL")
                    .addKeyValue("reason", "SESSION_EVICTION_FAILED")
                    .addKeyValue("action", "ABORT_SESSION")
                    .log("PostgreSQL advisory lock session eviction failed");
            meterRegistry.counter("kis.user_lock.cleanup", "result", "failure", "reason", "SESSION_EVICTION_FAILED")
                    .increment();
            return abortAfterEvictionFailure(connection, cleanupException);
        }
    }

    private CleanupResult abortAfterEvictionFailure(Connection connection, RuntimeException cleanupException) {
        try {
            connectionPool.abort(connection);
            meterRegistry.counter("kis.user_lock.cleanup", "result", "success", "reason", "SESSION_ABORTED")
                    .increment();
            return new CleanupResult(UserKisLockCleanupOutcome.SESSION_ABORTED, cleanupException);
        } catch (SQLException | RuntimeException abortException) {
            cleanupException.addSuppressed(abortException);
            boolean newlyPoisoned = connectionPool.markUnhealthy();
            if (newlyPoisoned) {
                log.atError()
                        .addKeyValue("event", "user_lock_coordination_poisoned")
                        .addKeyValue("target", "POSTGRESQL")
                        .addKeyValue("reason", "RELEASE_UNCONFIRMED")
                        .addKeyValue("action", "FAIL_FAST")
                        .log("KIS coordination pool is poisoned");
            }
            log.atError()
                    .addKeyValue("event", "user_lock_cleanup_failed")
                    .addKeyValue("target", "POSTGRESQL")
                    .addKeyValue("reason", "SESSION_ABORT_FAILED")
                    .addKeyValue("action", "RELEASE_UNCONFIRMED")
                    .log("PostgreSQL advisory lock release is unconfirmed");
            meterRegistry.counter("kis.user_lock.cleanup", "result", "failure", "reason", "SESSION_ABORT_FAILED")
                    .increment();
            return new CleanupResult(UserKisLockCleanupOutcome.RELEASE_UNCONFIRMED, cleanupException);
        }
    }

    private void logCleanupOutcome(UserKisLockCleanupOutcome outcome) {
        switch (outcome) {
            case RELEASED -> log.atDebug()
                    .addKeyValue("event", "user_lock_released")
                    .log("User KIS lock released");
            case SESSION_EVICTED -> log.atWarn()
                    .addKeyValue("event", "user_lock_session_evicted")
                    .log("User KIS lock session evicted");
            case SESSION_ABORTED -> log.atWarn()
                    .addKeyValue("event", "user_lock_session_aborted")
                    .log("User KIS lock session aborted");
            case RELEASE_UNCONFIRMED -> log.atError()
                    .addKeyValue("event", "user_lock_release_unconfirmed")
                    .log("User KIS lock release is unconfirmed");
        }
    }

    private void closeConnection(Connection connection, CleanupResult cleanupResult) {
        try {
            connection.close();
        } catch (SQLException exception) {
            if (cleanupResult != null && cleanupResult.outcome() == UserKisLockCleanupOutcome.SESSION_ABORTED) {
                return;
            }
            log.atError()
                    .addKeyValue("event", "user_lock_connection_close_failed")
                    .addKeyValue("target", "POSTGRESQL")
                    .log("PostgreSQL coordination connection close failed");
            meterRegistry.counter("kis.user_lock.cleanup", "result", "failure", "reason", "CONNECTION_CLOSE_EXCEPTION")
                    .increment();
        }
    }

    private UserKisCoordinationException coordinationUnavailable(
            UserKisCoordinationFailureReason reason,
            Throwable cause
    ) {
        log.atError()
                .addKeyValue("event", "user_lock_coordination_failed")
                .addKeyValue("target", "POSTGRESQL")
                .addKeyValue("reason", reason)
                .log("PostgreSQL coordination connection is unavailable");
        meterRegistry.counter("kis.user_lock.coordination_failure", "reason", reason.name()).increment();
        return new UserKisCoordinationException(reason, cause);
    }

    private enum UserKisLockCleanupReason {
        UNLOCK_FALSE,
        UNLOCK_EXCEPTION
    }

    private enum UserKisLockCleanupOutcome {
        RELEASED,
        SESSION_EVICTED,
        SESSION_ABORTED,
        RELEASE_UNCONFIRMED
    }

    private record CleanupResult(UserKisLockCleanupOutcome outcome, RuntimeException exception) {
    }
}
