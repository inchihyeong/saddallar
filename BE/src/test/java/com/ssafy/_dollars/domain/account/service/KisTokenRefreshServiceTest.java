package com.ssafy._dollars.domain.account.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.lenient;

import java.sql.SQLException;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.Optional;
import java.util.function.Supplier;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import com.ssafy._dollars.domain.account.coordination.LocalTokenRefreshSingleFlight;
import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationException;
import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationFailureReason;
import com.ssafy._dollars.domain.account.coordination.UserKisOperationCoordinator;
import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.domain.account.resilience.KisValidationResilienceExecutor;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheExecutionResult;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;
import com.ssafy._dollars.domain.account.token.KisTokenCacheReadResult;
import com.ssafy._dollars.domain.account.token.KisTokenCacheWriteResult;
import com.ssafy._dollars.domain.account.token.KisTokenStore;
import com.ssafy._dollars.domain.investment_bank.client.IbToken;
import com.ssafy._dollars.domain.investment_bank.service.IbsService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

@ExtendWith(MockitoExtension.class)
class KisTokenRefreshServiceTest {

    private static final Long USER_ID = 2001L;
    private static final Integer IB_ID = 1;
    private static final Integer ACCOUNT_ID = 100;
    private static final String ENVIRONMENT = "demo";
    private static final String PRODUCT_CODE = "01";

    @Mock AccountRepository accountRepository;
    @Mock KisTokenStore tokenStore;
    @Mock KisCredentialCrypto crypto;
    @Mock CredentialEncryptionKeyRegistry keyRegistry;
    @Mock IbsService ibsService;
    @Mock KisValidationResilienceExecutor kisResilience;
    @Mock RedisTokenCacheResilienceExecutor redisResilience;
    @Mock LocalTokenRefreshSingleFlight singleFlight;
    @Mock UserKisOperationCoordinator coordinator;
    @Mock Account account;

    private KisTokenRefreshService service;

    @BeforeEach
    void setUp() {
        service = new KisTokenRefreshService(
                accountRepository, tokenStore, crypto, keyRegistry, ibsService,
                kisResilience, redisResilience, singleFlight, coordinator,
                new SimpleMeterRegistry(), Duration.ZERO, Duration.ZERO, true
        );
        lenient().when(accountRepository.findByUserId(USER_ID)).thenReturn(Optional.of(account));
        lenient().when(account.getTradingEnvironment()).thenReturn(ENVIRONMENT);
        lenient().when(account.getAccountId()).thenReturn(ACCOUNT_ID);
        lenient().when(account.getUserId()).thenReturn(USER_ID);
        lenient().when(account.getIbId()).thenReturn(IB_ID);
        lenient().when(account.getAccountProductCode()).thenReturn(PRODUCT_CODE);
        lenient().when(account.getEncryptionKeyId()).thenReturn("v1");
        lenient().when(account.getEncryptionFormatVersion()).thenReturn((short) 1);
    }

    @Test
    void cacheHitReturnsWithoutDecryptOrKis() {
        given(tokenStore.read(USER_ID, ENVIRONMENT, ACCOUNT_ID))
                .willReturn(KisTokenCacheReadResult.hit("cached-token"));

        assertThat(service.refresh(USER_ID)).isEqualTo("cached-token");

        verify(tokenStore).read(USER_ID, ENVIRONMENT, ACCOUNT_ID);
        verifyNoInteractions(singleFlight, coordinator, crypto, ibsService);
    }

    @Test
    void cacheUnavailableNeverStartsRefresh() {
        given(tokenStore.read(USER_ID, ENVIRONMENT, ACCOUNT_ID))
                .willReturn(KisTokenCacheReadResult.unavailable());

        assertThatThrownBy(() -> service.refresh(USER_ID))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.TOKEN_REFRESH_UNAVAILABLE));

        verifyNoInteractions(singleFlight, coordinator, crypto, ibsService);
    }

    @Test
    void missDoubleChecksRedisThenDecryptsAndIssuesOneToken() {
        IbToken token = new IbToken("issued-token", LocalDateTime.of(2026, 9, 11, 13, 0));
        given(tokenStore.read(USER_ID, ENVIRONMENT, ACCOUNT_ID))
                .willReturn(KisTokenCacheReadResult.miss(), KisTokenCacheReadResult.miss());
        given(singleFlight.execute(eq(USER_ID), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(coordinator.tryExecute(eq(USER_ID), any())).willAnswer(invocation ->
                Optional.of(supplier(invocation, 1).get()));
        given(keyRegistry.getKey("v1")).willReturn(new byte[32]);
        given(account.getEncryptedAppKey()).willReturn(new byte[29]);
        given(account.getEncryptedSecretKey()).willReturn(new byte[31]);
        given(crypto.decrypt(any(), any(), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT), eq(PRODUCT_CODE),
                eq("v1"), eq(CredentialField.APP_KEY))).willReturn("app");
        given(crypto.decrypt(any(), any(), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT), eq(PRODUCT_CODE),
                eq("v1"), eq(CredentialField.SECRET_KEY))).willReturn("secret");
        given(kisResilience.execute(eq(ENVIRONMENT), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(ibsService.issueToken(IB_ID, "app", "secret", ENVIRONMENT)).willReturn(token);
        given(redisResilience.execute(any())).willAnswer(invocation -> {
            supplier(invocation, 0).get();
            return RedisTokenCacheExecutionResult.STORED;
        });
        given(tokenStore.save(USER_ID, ENVIRONMENT, ACCOUNT_ID, token))
                .willReturn(KisTokenCacheWriteResult.STORED);

        assertThat(service.refresh(USER_ID)).isEqualTo("issued-token");

        verify(tokenStore, org.mockito.Mockito.times(2)).read(USER_ID, ENVIRONMENT, ACCOUNT_ID);
        verify(tokenStore).save(USER_ID, ENVIRONMENT, ACCOUNT_ID, token);
        verify(ibsService).issueToken(IB_ID, "app", "secret", ENVIRONMENT);
        verify(crypto).decrypt(any(), any(), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT), eq(PRODUCT_CODE),
                eq("v1"), eq(CredentialField.APP_KEY));
        verify(crypto).decrypt(any(), any(), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT), eq(PRODUCT_CODE),
                eq("v1"), eq(CredentialField.SECRET_KEY));
        verify(crypto, never()).decrypt(any(), any(), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT), eq(PRODUCT_CODE),
                eq("v1"), eq(CredentialField.ACCOUNT_NUMBER));
    }

    @Test
    void lockDoubleCheckHitSkipsDecryptAndKis() {
        given(tokenStore.read(USER_ID, ENVIRONMENT, ACCOUNT_ID))
                .willReturn(KisTokenCacheReadResult.miss(), KisTokenCacheReadResult.hit("winner-token"));
        given(singleFlight.execute(eq(USER_ID), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(coordinator.tryExecute(eq(USER_ID), any())).willAnswer(invocation ->
                Optional.of(supplier(invocation, 1).get()));

        assertThat(service.refresh(USER_ID)).isEqualTo("winner-token");
        verify(tokenStore, org.mockito.Mockito.times(2)).read(USER_ID, ENVIRONMENT, ACCOUNT_ID);
        verifyNoInteractions(crypto, ibsService, redisResilience);
    }

    @Test
    void unsupportedStoredFormatStopsBeforeKis() {
        given(tokenStore.read(USER_ID, ENVIRONMENT, ACCOUNT_ID))
                .willReturn(KisTokenCacheReadResult.miss(), KisTokenCacheReadResult.miss());
        given(singleFlight.execute(eq(USER_ID), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(coordinator.tryExecute(eq(USER_ID), any())).willAnswer(invocation ->
                Optional.of(supplier(invocation, 1).get()));
        given(account.getEncryptionFormatVersion()).willReturn((short) 2);

        assertThatThrownBy(() -> service.refresh(USER_ID))
                .isInstanceOf(IllegalStateException.class)
                .hasMessage("unsupported credential encryption format");
        verifyNoInteractions(crypto, ibsService);
    }

    @Test
    void contendedLockReusesTokenWrittenByAnotherPod() {
        given(tokenStore.read(USER_ID, ENVIRONMENT, ACCOUNT_ID))
                .willReturn(KisTokenCacheReadResult.miss(), KisTokenCacheReadResult.hit("winner-token"));
        given(singleFlight.execute(eq(USER_ID), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(coordinator.tryExecute(eq(USER_ID), any())).willReturn(Optional.empty());

        assertThat(service.refresh(USER_ID)).isEqualTo("winner-token");
        verify(tokenStore, org.mockito.Mockito.times(2)).read(USER_ID, ENVIRONMENT, ACCOUNT_ID);
        verifyNoInteractions(crypto, ibsService, redisResilience);
    }

    @Test
    void contendedLockTimesOutWithoutIssuingToken() {
        given(tokenStore.read(USER_ID, ENVIRONMENT, ACCOUNT_ID))
                .willReturn(KisTokenCacheReadResult.miss(), KisTokenCacheReadResult.miss());
        given(singleFlight.execute(eq(USER_ID), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(coordinator.tryExecute(eq(USER_ID), any())).willReturn(Optional.empty());

        assertThatThrownBy(() -> service.refresh(USER_ID))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.TOKEN_REFRESH_UNAVAILABLE));
        verifyNoInteractions(crypto, ibsService);
    }

    @Test
    void coordinationPoolFailureReturnsUnavailableWithoutDecryptOrKis() {
        given(tokenStore.read(USER_ID, ENVIRONMENT, ACCOUNT_ID))
                .willReturn(KisTokenCacheReadResult.miss());
        given(singleFlight.execute(eq(USER_ID), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(coordinator.tryExecute(eq(USER_ID), any())).willThrow(new UserKisCoordinationException(
                UserKisCoordinationFailureReason.DATABASE_UNAVAILABLE,
                new SQLException("coordination database unavailable")
        ));

        assertThatThrownBy(() -> service.refresh(USER_ID))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.TOKEN_REFRESH_UNAVAILABLE));

        verifyNoInteractions(crypto, ibsService, redisResilience);
    }

    @Test
    void poisonedCoordinationPoolStopsRefreshBeforeDecryptKisAndRedisWrite() {
        given(tokenStore.read(USER_ID, ENVIRONMENT, ACCOUNT_ID))
                .willReturn(KisTokenCacheReadResult.miss());
        given(singleFlight.execute(eq(USER_ID), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(coordinator.tryExecute(eq(USER_ID), any())).willThrow(new UserKisCoordinationException(
                UserKisCoordinationFailureReason.POOL_UNHEALTHY,
                new SQLException("coordination pool is unhealthy")
        ));

        assertThatThrownBy(() -> service.refresh(USER_ID))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.TOKEN_REFRESH_UNAVAILABLE));

        verifyNoInteractions(crypto, ibsService, redisResilience);
    }

    @Test
    void redisWriteFailureDoesNotReturnFreshToken() {
        IbToken token = new IbToken("issued-token", LocalDateTime.of(2026, 9, 11, 13, 0));
        given(tokenStore.read(USER_ID, ENVIRONMENT, ACCOUNT_ID))
                .willReturn(KisTokenCacheReadResult.miss(), KisTokenCacheReadResult.miss());
        given(singleFlight.execute(eq(USER_ID), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(coordinator.tryExecute(eq(USER_ID), any())).willAnswer(invocation ->
                Optional.of(supplier(invocation, 1).get()));
        given(keyRegistry.getKey("v1")).willReturn(new byte[32]);
        given(account.getEncryptedAppKey()).willReturn(new byte[29]);
        given(account.getEncryptedSecretKey()).willReturn(new byte[31]);
        given(crypto.decrypt(any(), any(), anyLong(), eq(IB_ID), eq(ENVIRONMENT), eq(PRODUCT_CODE),
                eq("v1"), eq(CredentialField.APP_KEY))).willReturn("app");
        given(crypto.decrypt(any(), any(), anyLong(), eq(IB_ID), eq(ENVIRONMENT), eq(PRODUCT_CODE),
                eq("v1"), eq(CredentialField.SECRET_KEY))).willReturn("secret");
        given(kisResilience.execute(eq(ENVIRONMENT), any())).willAnswer(invocation -> supplier(invocation, 1).get());
        given(ibsService.issueToken(IB_ID, "app", "secret", ENVIRONMENT)).willReturn(token);
        given(redisResilience.execute(any())).willReturn(RedisTokenCacheExecutionResult.RETRY_EXHAUSTED);

        assertThatThrownBy(() -> service.refresh(USER_ID))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.TOKEN_REFRESH_UNAVAILABLE));
        verify(ibsService).issueToken(IB_ID, "app", "secret", ENVIRONMENT);
    }

    @SuppressWarnings("unchecked")
    private static <T> Supplier<T> supplier(
            org.mockito.invocation.InvocationOnMock invocation,
            int argumentIndex
    ) {
        return invocation.getArgument(argumentIndex, Supplier.class);
    }
}
