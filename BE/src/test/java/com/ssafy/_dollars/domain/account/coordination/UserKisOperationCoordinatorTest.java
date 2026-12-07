package com.ssafy._dollars.domain.account.coordination;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.SQLNonTransientConnectionException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

@ExtendWith(MockitoExtension.class)
class UserKisOperationCoordinatorTest {

    private static final long USER_ID = 2001L;

    @Mock
    UserKisLockConnectionPool connectionPool;

    @Mock
    Connection connection;

    @Mock
    PreparedStatement lockStatement;

    @Mock
    PreparedStatement unlockStatement;

    @Mock
    ResultSet lockResult;

    @Mock
    ResultSet unlockResult;

    private SimpleMeterRegistry meterRegistry;
    private UserKisOperationCoordinator coordinator;

    @BeforeEach
    void setUp() throws SQLException {
        meterRegistry = new SimpleMeterRegistry();
        coordinator = new UserKisOperationCoordinator(connectionPool, meterRegistry);

        lenient().when(connectionPool.getConnection()).thenReturn(connection);
        lenient().when(connectionPool.isHealthy()).thenReturn(true);
        lenient().when(connection.prepareStatement(anyString())).thenAnswer(invocation -> {
            String sql = invocation.getArgument(0, String.class);
            return sql.contains("pg_try_advisory_lock") ? lockStatement : unlockStatement;
        });
        lenient().when(lockStatement.executeQuery()).thenReturn(lockResult);
        lenient().when(lockResult.next()).thenReturn(true);
        lenient().when(lockResult.getBoolean(1)).thenReturn(true);
    }

    @Test
    void returnsOperationResultWhenUnlockSucceeds() throws SQLException {
        given(unlockStatement.executeQuery()).willReturn(unlockResult);
        given(unlockResult.next()).willReturn(true);
        given(unlockResult.getBoolean(1)).willReturn(true);

        assertThat(coordinator.tryExecute(USER_ID, () -> "completed")).contains("completed");

        verify(connectionPool, never()).evict(connection);
    }

    @Test
    void evictsSessionButPreservesCompletedOperationWhenUnlockReturnsFalse() throws SQLException {
        given(unlockStatement.executeQuery()).willReturn(unlockResult);
        given(unlockResult.next()).willReturn(true);
        given(unlockResult.getBoolean(1)).willReturn(false);

        assertThat(coordinator.tryExecute(USER_ID, () -> "completed")).contains("completed");

        verify(connectionPool).evict(connection);
        assertThat(meterRegistry.get("kis.user_lock.cleanup")
                .tag("result", "failure")
                .tag("reason", "UNLOCK_FALSE")
                .counter()
                .count()).isEqualTo(1.0);
        assertThat(meterRegistry.get("kis.user_lock.cleanup")
                .tag("result", "success")
                .tag("reason", "SESSION_EVICTED")
                .counter()
                .count()).isEqualTo(1.0);
    }

    @Test
    void evictsSessionButPreservesCompletedOperationWhenUnlockThrowsSqlException() throws SQLException {
        given(unlockStatement.executeQuery()).willThrow(new SQLException("unlock failed"));

        assertThat(coordinator.tryExecute(USER_ID, () -> "completed")).contains("completed");

        verify(connectionPool).evict(connection);
        assertThat(meterRegistry.get("kis.user_lock.cleanup")
                .tag("result", "failure")
                .tag("reason", "UNLOCK_EXCEPTION")
                .counter()
                .count()).isEqualTo(1.0);
    }

    @Test
    void preservesCompletedOperationEvenWhenSessionEvictionAlsoFails() throws SQLException {
        given(unlockStatement.executeQuery()).willThrow(new SQLException("unlock failed"));
        doThrow(new IllegalStateException("eviction failed")).when(connectionPool).evict(connection);

        assertThat(coordinator.tryExecute(USER_ID, () -> "completed")).contains("completed");

        assertThat(meterRegistry.get("kis.user_lock.cleanup")
                .tag("result", "failure")
                .tag("reason", "SESSION_EVICTION_FAILED")
                .counter()
                .count()).isEqualTo(1.0);
        verify(connectionPool).abort(connection);
        assertThat(meterRegistry.get("kis.user_lock.cleanup")
                .tag("result", "success")
                .tag("reason", "SESSION_ABORTED")
                .counter()
                .count()).isEqualTo(1.0);
    }

    @Test
    void recordsUnconfirmedReleaseWhenEvictionAndAbortBothFail() throws SQLException {
        given(unlockStatement.executeQuery()).willThrow(new SQLException("unlock failed"));
        doThrow(new IllegalStateException("eviction failed")).when(connectionPool).evict(connection);
        doThrow(new SQLException("abort failed")).when(connectionPool).abort(connection);

        assertThat(coordinator.tryExecute(USER_ID, () -> "completed")).contains("completed");

        verify(connectionPool).abort(connection);
        assertThat(meterRegistry.get("kis.user_lock.cleanup")
                .tag("result", "failure")
                .tag("reason", "SESSION_ABORT_FAILED")
                .counter()
                .count()).isEqualTo(1.0);
        verify(connectionPool).markUnhealthy();
    }

    @Test
    void preservesBusinessFailureAndSuppressesUnlockCleanupFailure() throws SQLException {
        given(unlockStatement.executeQuery()).willThrow(new SQLException("unlock failed"));
        BusinessException operationFailure = new BusinessException(ErrorCode.ACCOUNT_ALREADY_CONNECTED);

        assertThatThrownBy(() -> coordinator.tryExecute(USER_ID, () -> {
            throw operationFailure;
        })).isSameAs(operationFailure);

        assertThat(operationFailure.getSuppressed()).hasSize(1);
        verify(connectionPool).evict(connection);
    }

    @Test
    void distinguishesPoolExhaustionFromDatabaseUnavailability() throws SQLException {
        given(connectionPool.getConnection()).willThrow(new SQLException("connection unavailable"));
        given(connectionPool.isSaturated()).willReturn(true);

        assertThatThrownBy(() -> coordinator.tryExecute(USER_ID, () -> "not-run"))
                .isInstanceOfSatisfying(UserKisCoordinationException.class, exception ->
                        assertThat(exception.reason()).isEqualTo(UserKisCoordinationFailureReason.POOL_EXHAUSTED));

        given(connectionPool.isSaturated()).willReturn(false);

        assertThatThrownBy(() -> coordinator.tryExecute(USER_ID, () -> "not-run"))
                .isInstanceOfSatisfying(UserKisCoordinationException.class, exception ->
                        assertThat(exception.reason()).isEqualTo(UserKisCoordinationFailureReason.DATABASE_UNAVAILABLE));
    }

    @Test
    void classifiesLockSqlFailureAsDatabaseUnavailableEvenWhenPoolIsSaturated() throws SQLException {
        given(lockStatement.executeQuery()).willThrow(new SQLException("lock SQL failed"));
        lenient().when(connectionPool.isSaturated()).thenReturn(true);
        AtomicInteger supplierCalls = new AtomicInteger();

        assertThatThrownBy(() -> coordinator.tryExecute(USER_ID, () -> {
            supplierCalls.incrementAndGet();
            return "not-run";
        })).isInstanceOfSatisfying(UserKisCoordinationException.class, exception ->
                assertThat(exception.reason()).isEqualTo(UserKisCoordinationFailureReason.DATABASE_UNAVAILABLE));

        assertThat(supplierCalls).hasValue(0);
    }

    @Test
    void poisonsPoolAfterUnconfirmedReleaseAndFailsSubsequentCoordinationFast() throws SQLException {
        AtomicBoolean healthy = configureMutablePoolHealth();
        given(unlockStatement.executeQuery()).willThrow(new SQLException("unlock failed"));
        doThrow(new IllegalStateException("eviction failed")).when(connectionPool).evict(connection);
        doThrow(new SQLException("abort failed")).when(connectionPool).abort(connection);
        AtomicInteger supplierCalls = new AtomicInteger();

        assertThat(coordinator.tryExecute(USER_ID, () -> {
            supplierCalls.incrementAndGet();
            return "completed";
        })).contains("completed");
        assertThat(healthy).isFalse();

        assertThatThrownBy(() -> coordinator.tryExecute(USER_ID + 1, () -> {
            supplierCalls.incrementAndGet();
            return "must-not-run";
        })).isInstanceOfSatisfying(UserKisCoordinationException.class, exception ->
                assertThat(exception.reason()).isEqualTo(UserKisCoordinationFailureReason.POOL_UNHEALTHY));

        assertThat(supplierCalls).hasValue(1);
        verify(connectionPool).markUnhealthy();
    }

    @Test
    void preservesBusinessFailureAndPoisonsPoolWhenReleaseIsUnconfirmed() throws SQLException {
        AtomicBoolean healthy = configureMutablePoolHealth();
        given(unlockStatement.executeQuery()).willThrow(new SQLException("unlock failed"));
        doThrow(new IllegalStateException("eviction failed")).when(connectionPool).evict(connection);
        doThrow(new SQLException("abort failed")).when(connectionPool).abort(connection);
        BusinessException operationFailure = new BusinessException(ErrorCode.INVALID_IB_ACCOUNT);

        assertThatThrownBy(() -> coordinator.tryExecute(USER_ID, () -> {
            throw operationFailure;
        })).isSameAs(operationFailure);

        assertThat(operationFailure.getSuppressed()).hasSize(1);
        assertThat(healthy).isFalse();
    }

    private AtomicBoolean configureMutablePoolHealth() throws SQLException {
        AtomicBoolean healthy = new AtomicBoolean(true);
        lenient().when(connectionPool.isHealthy()).thenAnswer(invocation -> healthy.get());
        lenient().when(connectionPool.getConnection()).thenAnswer(invocation -> {
            if (!healthy.get()) {
                throw new SQLNonTransientConnectionException("KIS coordination pool is unhealthy");
            }
            return connection;
        });
        lenient().when(connectionPool.markUnhealthy()).thenAnswer(invocation -> healthy.compareAndSet(true, false));
        return healthy;
    }
}
