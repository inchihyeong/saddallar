package com.ssafy._dollars.domain.account.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import java.sql.SQLException;
import java.time.LocalDateTime;
import java.util.Optional;
import java.util.function.Supplier;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InOrder;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationException;
import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationFailureReason;
import com.ssafy._dollars.domain.account.coordination.UserKisOperationCoordinator;
import com.ssafy._dollars.domain.account.resilience.KisValidationResilienceExecutor;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheExecutionResult;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;
import com.ssafy._dollars.domain.account.token.KisTokenCacheWriteResult;
import com.ssafy._dollars.domain.account.token.KisTokenStore;
import com.ssafy._dollars.domain.investment_bank.client.IbToken;
import com.ssafy._dollars.domain.investment_bank.dto.request.AccountRegist;
import com.ssafy._dollars.domain.investment_bank.service.IbsService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

@ExtendWith(MockitoExtension.class)
class AccountConnectionServiceTest {

    private static final Long USER_ID = 2001L;
    private static final Integer IB_ID = 1;
    private static final Integer ACCOUNT_ID = 100;
    private static final String ENVIRONMENT = "demo";
    private static final String PRODUCT_CODE = "01";
    private static final String APP_KEY = "test-app-key";
    private static final String SECRET_KEY = "test-secret-key";
    private static final String ACCOUNT_NUMBER = "01234567";

    @Mock
    AccountService accountService;

    @Mock
    IbsService ibsService;

    @Mock
    KisValidationResilienceExecutor kisValidationResilienceExecutor;

    @Mock
    KisTokenStore kisTokenStore;

    @Mock
    RedisTokenCacheResilienceExecutor redisTokenCacheResilienceExecutor;

    @Mock
    UserKisOperationCoordinator coordinator;

    @Mock
    Account account;

    private AccountConnectionService accountConnectionService;

    @BeforeEach
    void setUp() {
        accountConnectionService = new AccountConnectionService(
                accountService,
                ibsService,
                kisValidationResilienceExecutor,
                kisTokenStore,
                redisTokenCacheResilienceExecutor,
                new SimpleMeterRegistry(),
                coordinator
        );
        lenient().when(coordinator.tryExecute(eq(USER_ID), any())).thenAnswer(invocation ->
                Optional.of(supplier(invocation, 1).get()));
    }

    @Test
    void connectsInOrderAndCachesTheSameTokenAfterDatabasePersistence() {
        IbToken token = new IbToken("test-access-token", LocalDateTime.of(2026, 9, 11, 12, 0));
        given(kisValidationResilienceExecutor.execute(eq(ENVIRONMENT), any()))
                .willAnswer(invocation -> supplier(invocation, 1).get());
        given(ibsService.validateIbs(any(AccountRegist.class), eq(PRODUCT_CODE), eq(ENVIRONMENT)))
                .willReturn(token);
        given(accountService.register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        )).willReturn(account);
        given(account.getAccountId()).willReturn(ACCOUNT_ID);
        given(account.getIbId()).willReturn(IB_ID);
        given(account.getTradingEnvironment()).willReturn(ENVIRONMENT);
        given(redisTokenCacheResilienceExecutor.execute(any())).willAnswer(invocation -> {
            KisTokenCacheWriteResult writeResult = (KisTokenCacheWriteResult) supplier(invocation, 0).get();
            return writeResult == KisTokenCacheWriteResult.STORED
                    ? RedisTokenCacheExecutionResult.STORED
                    : RedisTokenCacheExecutionResult.SKIPPED_EXPIRED;
        });
        given(kisTokenStore.save(USER_ID, ENVIRONMENT, ACCOUNT_ID, token))
                .willReturn(KisTokenCacheWriteResult.STORED);

        AccountConnectionResult result = accountConnectionService.connect(command());

        assertThat(result.accountId()).isEqualTo(ACCOUNT_ID);
        assertThat(result.ibId()).isEqualTo(IB_ID);
        assertThat(result.tradingEnvironment()).isEqualTo(ENVIRONMENT);
        InOrder inOrder = inOrder(accountService, ibsService, kisTokenStore);
        inOrder.verify(accountService, org.mockito.Mockito.times(2)).ensureNotConnected(USER_ID);
        inOrder.verify(ibsService).validateIbs(any(AccountRegist.class), eq(PRODUCT_CODE), eq(ENVIRONMENT));
        inOrder.verify(accountService).register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        );
        inOrder.verify(kisTokenStore).save(USER_ID, ENVIRONMENT, ACCOUNT_ID, token);
        verify(kisTokenStore).save(USER_ID, ENVIRONMENT, ACCOUNT_ID, token);
    }

    @Test
    void duplicatePrecheckStopsBeforeKisValidationPersistenceAndRedis() {
        doThrow(new BusinessException(ErrorCode.ACCOUNT_ALREADY_CONNECTED))
                .when(accountService).ensureNotConnected(USER_ID);

        assertThatThrownBy(() -> accountConnectionService.connect(command()))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.ACCOUNT_ALREADY_CONNECTED)
                );

        verifyNoInteractions(ibsService, kisValidationResilienceExecutor, kisTokenStore, redisTokenCacheResilienceExecutor);
        verify(accountService, never()).register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        );
    }

    @Test
    void kisFailureStopsBeforeDatabasePersistenceAndRedis() {
        doThrow(new BusinessException(ErrorCode.IB_UNAVAILABLE))
                .when(kisValidationResilienceExecutor).execute(eq(ENVIRONMENT), any());

        assertThatThrownBy(() -> accountConnectionService.connect(command()))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.IB_UNAVAILABLE)
                );

        verify(accountService, org.mockito.Mockito.times(2)).ensureNotConnected(USER_ID);
        verifyNoInteractions(ibsService, kisTokenStore, redisTokenCacheResilienceExecutor);
        verify(accountService, never()).register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        );
    }

    @Test
    void databaseFailureStopsBeforeRedisCacheWrite() {
        IbToken token = new IbToken("test-access-token", LocalDateTime.of(2026, 9, 11, 12, 0));
        given(kisValidationResilienceExecutor.execute(eq(ENVIRONMENT), any()))
                .willAnswer(invocation -> supplier(invocation, 1).get());
        given(ibsService.validateIbs(any(AccountRegist.class), eq(PRODUCT_CODE), eq(ENVIRONMENT)))
                .willReturn(token);
        doThrow(new BusinessException(ErrorCode.ACCOUNT_ALREADY_CONNECTED)).when(accountService).register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        );

        assertThatThrownBy(() -> accountConnectionService.connect(command()))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.ACCOUNT_ALREADY_CONNECTED)
                );

        verifyNoInteractions(kisTokenStore, redisTokenCacheResilienceExecutor);
    }

    @Test
    void lockContentionReturnsInProgressWithoutKisOrPersistence() {
        given(coordinator.tryExecute(eq(USER_ID), any())).willReturn(Optional.empty());
        given(accountService.isConnected(USER_ID)).willReturn(false);

        assertThatThrownBy(() -> accountConnectionService.connect(command()))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.ACCOUNT_CONNECTION_IN_PROGRESS));

        verifyNoInteractions(ibsService, kisValidationResilienceExecutor, kisTokenStore,
                redisTokenCacheResilienceExecutor);
        verify(accountService, never()).register(any(), any(), any(), any(), any(), any(), any());
    }

    @Test
    void lockContentionAfterWinnerCommitReturnsAlreadyConnected() {
        given(coordinator.tryExecute(eq(USER_ID), any())).willReturn(Optional.empty());
        given(accountService.isConnected(USER_ID)).willReturn(true);

        assertThatThrownBy(() -> accountConnectionService.connect(command()))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.ACCOUNT_ALREADY_CONNECTED));

        verifyNoInteractions(ibsService, kisValidationResilienceExecutor, kisTokenStore,
                redisTokenCacheResilienceExecutor);
    }

    @Test
    void coordinationPoolFailureReturnsServiceUnavailableWithoutKisOrPersistence() {
        given(coordinator.tryExecute(eq(USER_ID), any())).willThrow(new UserKisCoordinationException(
                UserKisCoordinationFailureReason.POOL_EXHAUSTED,
                new SQLException("coordination pool exhausted")
        ));

        assertThatThrownBy(() -> accountConnectionService.connect(command()))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.SERVICE_UNAVAILABLE));

        verifyNoInteractions(ibsService, kisValidationResilienceExecutor, kisTokenStore,
                redisTokenCacheResilienceExecutor);
        verify(accountService, never()).register(any(), any(), any(), any(), any(), any(), any());
    }

    @Test
    void poisonedCoordinationPoolReturnsServiceUnavailableWithoutKisOrPersistence() {
        given(coordinator.tryExecute(eq(USER_ID), any())).willThrow(new UserKisCoordinationException(
                UserKisCoordinationFailureReason.POOL_UNHEALTHY,
                new SQLException("coordination pool is unhealthy")
        ));

        assertThatThrownBy(() -> accountConnectionService.connect(command()))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.SERVICE_UNAVAILABLE));

        verifyNoInteractions(ibsService, kisValidationResilienceExecutor, kisTokenStore,
                redisTokenCacheResilienceExecutor);
        verify(accountService, never()).register(any(), any(), any(), any(), any(), any(), any());
    }

    @Test
    void redisFailureAfterDatabasePersistenceReturnsConnectionSuccessWithoutKisRetry() {
        IbToken token = new IbToken("test-access-token", LocalDateTime.of(2026, 9, 11, 12, 0));
        given(kisValidationResilienceExecutor.execute(eq(ENVIRONMENT), any()))
                .willAnswer(invocation -> supplier(invocation, 1).get());
        given(ibsService.validateIbs(any(AccountRegist.class), eq(PRODUCT_CODE), eq(ENVIRONMENT)))
                .willReturn(token);
        given(accountService.register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        )).willReturn(account);
        given(account.getAccountId()).willReturn(ACCOUNT_ID);
        given(account.getIbId()).willReturn(IB_ID);
        given(account.getTradingEnvironment()).willReturn(ENVIRONMENT);
        given(redisTokenCacheResilienceExecutor.execute(any()))
                .willReturn(RedisTokenCacheExecutionResult.RETRY_EXHAUSTED);

        AccountConnectionResult result = accountConnectionService.connect(command());

        assertThat(result.tradingEnvironment()).isEqualTo(ENVIRONMENT);
        verify(ibsService).validateIbs(any(AccountRegist.class), eq(PRODUCT_CODE), eq(ENVIRONMENT));
        verify(accountService).register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        );
        verifyNoInteractions(kisTokenStore);
    }

    @Test
    void unexpectedRedisRuntimeAfterDatabasePersistenceStillReturnsConnectionSuccess() {
        IbToken token = new IbToken("test-access-token", LocalDateTime.of(2026, 9, 11, 12, 0));
        given(kisValidationResilienceExecutor.execute(eq(ENVIRONMENT), any()))
                .willAnswer(invocation -> supplier(invocation, 1).get());
        given(ibsService.validateIbs(any(AccountRegist.class), eq(PRODUCT_CODE), eq(ENVIRONMENT)))
                .willReturn(token);
        given(accountService.register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        )).willReturn(account);
        given(account.getAccountId()).willReturn(ACCOUNT_ID);
        given(account.getIbId()).willReturn(IB_ID);
        given(account.getTradingEnvironment()).willReturn(ENVIRONMENT);
        given(redisTokenCacheResilienceExecutor.execute(any()))
                .willReturn(RedisTokenCacheExecutionResult.UNEXPECTED);

        AccountConnectionResult result = accountConnectionService.connect(command());

        assertThat(result.tradingEnvironment()).isEqualTo(ENVIRONMENT);
        verify(ibsService).validateIbs(any(AccountRegist.class), eq(PRODUCT_CODE), eq(ENVIRONMENT));
        verify(accountService).register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        );
    }

    @Test
    void commandAndExistingKisRequestRedactCredentialsInToString() {
        String commandText = command().toString();
        String requestText = new AccountRegist(IB_ID, ACCOUNT_NUMBER, APP_KEY, SECRET_KEY).toString();

        assertThat(commandText)
                .contains("<redacted>")
                .doesNotContain(APP_KEY, SECRET_KEY, ACCOUNT_NUMBER);
        assertThat(requestText)
                .contains("<redacted>")
                .doesNotContain(APP_KEY, SECRET_KEY, ACCOUNT_NUMBER);
    }

    private AccountConnectionCommand command() {
        return new AccountConnectionCommand(
                USER_ID,
                IB_ID,
                ENVIRONMENT,
                PRODUCT_CODE,
                APP_KEY,
                SECRET_KEY,
                ACCOUNT_NUMBER
        );
    }

    @SuppressWarnings("unchecked")
    private static <T> Supplier<T> supplier(
            org.mockito.invocation.InvocationOnMock invocation,
            int argumentIndex
    ) {
        return invocation.getArgument(argumentIndex, Supplier.class);
    }
}
