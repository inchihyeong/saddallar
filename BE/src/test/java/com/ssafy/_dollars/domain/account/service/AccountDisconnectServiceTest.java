package com.ssafy._dollars.domain.account.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import java.sql.SQLException;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Supplier;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InOrder;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationException;
import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationFailureReason;
import com.ssafy._dollars.domain.account.coordination.UserKisOperationCoordinator;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheCleanupExecutionResult;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;
import com.ssafy._dollars.domain.account.token.KisTokenStore;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

@ExtendWith(MockitoExtension.class)
class AccountDisconnectServiceTest {

    private static final Long USER_ID = 2001L;
    private static final Integer ACCOUNT_ID = 100;
    private static final String ENVIRONMENT = "real";

    @Mock
    AccountService accountService;

    @Mock
    KisTokenStore kisTokenStore;

    @Mock
    RedisTokenCacheResilienceExecutor redisResilience;

    @Mock
    UserKisOperationCoordinator coordinator;

    private AccountDisconnectService disconnectService;

    @BeforeEach
    void setUp() {
        disconnectService = new AccountDisconnectService(
                accountService,
                kisTokenStore,
                redisResilience,
                coordinator,
                new SimpleMeterRegistry()
        );
    }

    @Test
    void deletesAccountUnderUserLockThenDeletesOldAccountScopedTokenAfterLock() {
        AccountDisconnectTarget target = new AccountDisconnectTarget(ACCOUNT_ID, ENVIRONMENT);
        AtomicBoolean insideCoordinator = new AtomicBoolean(false);
        given(accountService.disconnect(USER_ID)).willReturn(Optional.of(target));
        given(coordinator.execute(eq(USER_ID), any())).willAnswer(invocation -> {
            insideCoordinator.set(true);
            try {
                return Optional.of(supplier(invocation, 1).get());
            } finally {
                insideCoordinator.set(false);
            }
        });
        given(redisResilience.executeDelete(any())).willAnswer(invocation -> {
            assertThat(insideCoordinator).isFalse();
            boolean deleted = (Boolean) supplier(invocation, 0).get();
            return deleted
                    ? RedisTokenCacheCleanupExecutionResult.DELETED
                    : RedisTokenCacheCleanupExecutionResult.ALREADY_ABSENT;
        });
        given(kisTokenStore.delete(USER_ID, ENVIRONMENT, ACCOUNT_ID)).willReturn(true);

        AccountDisconnectResult result = disconnectService.disconnect(USER_ID);

        assertThat(result.status()).isEqualTo(AccountDisconnectResult.Status.DISCONNECTED);
        assertThat(result.tokenCacheCleanup()).isEqualTo(RedisTokenCacheCleanupExecutionResult.DELETED);
        InOrder order = inOrder(coordinator, accountService, redisResilience, kisTokenStore);
        order.verify(coordinator).execute(eq(USER_ID), any());
        order.verify(accountService).disconnect(USER_ID);
        order.verify(redisResilience).executeDelete(any());
        order.verify(kisTokenStore).delete(USER_ID, ENVIRONMENT, ACCOUNT_ID);
    }

    @Test
    void accountAlreadyAbsentIsIdempotentAndDoesNotDeleteRedisToken() {
        given(accountService.disconnect(USER_ID)).willReturn(Optional.empty());
        given(coordinator.execute(eq(USER_ID), any())).willAnswer(invocation ->
                Optional.of(supplier(invocation, 1).get()));

        AccountDisconnectResult result = disconnectService.disconnect(USER_ID);

        assertThat(result.status()).isEqualTo(AccountDisconnectResult.Status.ALREADY_DISCONNECTED);
        assertThat(result.tokenCacheCleanup()).isNull();
        verifyNoInteractions(kisTokenStore, redisResilience);
    }

    @Test
    void lockContentionReturnsGenericOperationInProgressWithoutDeletingAccount() {
        given(coordinator.execute(eq(USER_ID), any())).willReturn(Optional.empty());

        assertThatThrownBy(() -> disconnectService.disconnect(USER_ID))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.ACCOUNT_OPERATION_IN_PROGRESS));

        verify(accountService, never()).disconnect(any());
        verifyNoInteractions(kisTokenStore, redisResilience);
    }

    @Test
    void coordinationFailureMapsToServiceUnavailableWithoutDatabaseOrRedisWork() {
        given(coordinator.execute(eq(USER_ID), any())).willThrow(new UserKisCoordinationException(
                UserKisCoordinationFailureReason.POOL_UNHEALTHY,
                new SQLException("coordination unavailable")
        ));

        assertThatThrownBy(() -> disconnectService.disconnect(USER_ID))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.SERVICE_UNAVAILABLE));

        verifyNoInteractions(accountService, kisTokenStore, redisResilience);
    }

    @Test
    void databaseDeleteFailurePropagatesAndSkipsRedisCleanup() {
        BusinessException failure = new BusinessException(ErrorCode.INTERNAL_ERROR);
        given(coordinator.execute(eq(USER_ID), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(accountService.disconnect(USER_ID)).willThrow(failure);

        assertThatThrownBy(() -> disconnectService.disconnect(USER_ID))
                .isSameAs(failure);

        verifyNoInteractions(kisTokenStore, redisResilience);
    }

    @Test
    void redisCleanupFailureDoesNotUndoCommittedDisconnect() {
        AccountDisconnectTarget target = new AccountDisconnectTarget(ACCOUNT_ID, ENVIRONMENT);
        given(accountService.disconnect(USER_ID)).willReturn(Optional.of(target));
        given(coordinator.execute(eq(USER_ID), any())).willAnswer(invocation ->
                Optional.of(supplier(invocation, 1).get()));
        given(redisResilience.executeDelete(any()))
                .willReturn(RedisTokenCacheCleanupExecutionResult.RETRY_EXHAUSTED);

        AccountDisconnectResult result = disconnectService.disconnect(USER_ID);

        assertThat(result.status()).isEqualTo(AccountDisconnectResult.Status.DISCONNECTED);
        assertThat(result.tokenCacheCleanup()).isEqualTo(RedisTokenCacheCleanupExecutionResult.RETRY_EXHAUSTED);
        verify(accountService).disconnect(USER_ID);
        verify(redisResilience).executeDelete(any());
    }

    @Test
    void alreadyAbsentRedisKeyIsSuccessfulCleanup() {
        AccountDisconnectTarget target = new AccountDisconnectTarget(ACCOUNT_ID, ENVIRONMENT);
        given(accountService.disconnect(USER_ID)).willReturn(Optional.of(target));
        given(coordinator.execute(eq(USER_ID), any())).willAnswer(invocation ->
                Optional.of(supplier(invocation, 1).get()));
        given(redisResilience.executeDelete(any()))
                .willReturn(RedisTokenCacheCleanupExecutionResult.ALREADY_ABSENT);

        AccountDisconnectResult result = disconnectService.disconnect(USER_ID);

        assertThat(result.tokenCacheCleanup()).isEqualTo(RedisTokenCacheCleanupExecutionResult.ALREADY_ABSENT);
        assertThat(result.tokenCacheCleanup().isSuccessful()).isTrue();
    }

    @SuppressWarnings("unchecked")
    private static <T> Supplier<T> supplier(
            org.mockito.invocation.InvocationOnMock invocation,
            int argumentIndex
    ) {
        return invocation.getArgument(argumentIndex, Supplier.class);
    }
}
