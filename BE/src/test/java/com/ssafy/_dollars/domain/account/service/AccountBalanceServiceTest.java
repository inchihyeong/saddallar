package com.ssafy._dollars.domain.account.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import java.util.List;
import java.util.Optional;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InOrder;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.domain.account.token.KisTokenStore;
import com.ssafy._dollars.domain.investment_bank.client.KisBalanceClient;
import com.ssafy._dollars.domain.investment_bank.client.KisBalanceSnapshot;
import com.ssafy._dollars.domain.investment_bank.client.KisTokenRejectedException;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

@ExtendWith(MockitoExtension.class)
class AccountBalanceServiceTest {

    private static final Long USER_ID = 42L;
    private static final Integer ACCOUNT_ID = 7;
    private static final byte[] KEY = new byte[32];
    private static final KisBalanceSnapshot SNAPSHOT =
            new KisBalanceSnapshot(29_390L, 29_390L, 29_390L, 29_995L, 609L, -4L, 29_995L, List.of());

    @Mock AccountRepository accountRepository;
    @Mock CredentialEncryptionKeyRegistry keyRegistry;
    @Mock KisCredentialCrypto crypto;
    @Mock KisTokenRefreshService tokenRefreshService;
    @Mock KisTokenStore tokenStore;
    @Mock KisBalanceClient balanceClient;

    @InjectMocks AccountBalanceService service;

    private Account account;

    @BeforeEach
    void setUp() {
        account = Account.create(
                USER_ID, 1, "real", "01",
                new byte[29], new byte[29], new byte[36],
                (short) 1, "v1");
        ReflectionTestUtils.setField(account, "accountId", ACCOUNT_ID);
    }

    @Test
    void decryptsThenCallsKisWithCachedToken() {
        connectedAccount();
        given(tokenRefreshService.refresh(USER_ID)).willReturn("TOKEN-1");
        given(balanceClient.fetch("real", "TOKEN-1", "APPKEY", "SECRET", "01234567", "01"))
                .willReturn(SNAPSHOT);

        KisBalanceSnapshot result = service.getBalance(USER_ID);

        assertThat(result).isSameAs(SNAPSHOT);
        verify(tokenStore, never()).delete(any(), anyString(), any());
        verify(tokenRefreshService, times(1)).refresh(USER_ID);
    }

    @Test
    void missingAccountIs404BeforeAnyDecryptOrKis() {
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.empty());

        assertThatThrownBy(() -> service.getBalance(USER_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.RESOURCE_NOT_FOUND);
        verifyNoInteractions(crypto, tokenRefreshService, balanceClient);
    }

    @Test
    void rejectedTokenIsEvictedRefreshedAndRetriedExactlyOnce() {
        // 💰 재시도 규칙의 본론. 순서까지 본다 — 캐시 삭제가 재발급보다 앞이어야 새 토큰이 나온다.
        connectedAccount();
        given(tokenRefreshService.refresh(USER_ID)).willReturn("STALE", "FRESH");
        given(balanceClient.fetch("real", "STALE", "APPKEY", "SECRET", "01234567", "01"))
                .willThrow(new KisTokenRejectedException());
        given(balanceClient.fetch("real", "FRESH", "APPKEY", "SECRET", "01234567", "01"))
                .willReturn(SNAPSHOT);

        KisBalanceSnapshot result = service.getBalance(USER_ID);

        assertThat(result).isSameAs(SNAPSHOT);
        InOrder order = inOrder(tokenRefreshService, tokenStore, balanceClient);
        order.verify(tokenRefreshService).refresh(USER_ID);
        order.verify(balanceClient).fetch("real", "STALE", "APPKEY", "SECRET", "01234567", "01");
        order.verify(tokenStore).delete(USER_ID, "real", ACCOUNT_ID);
        order.verify(tokenRefreshService).refresh(USER_ID);
        order.verify(balanceClient).fetch("real", "FRESH", "APPKEY", "SECRET", "01234567", "01");
        verify(tokenRefreshService, times(2)).refresh(USER_ID);
    }

    @Test
    void secondRejectionStopsRetryingAndBecomesUserError() {
        // 💰 두 번째도 거부되면 멈춘다. 계속 돌면 KIS 발급 제한(24h 1회)에 걸려 전 사용자가 막힌다.
        connectedAccount();
        given(tokenRefreshService.refresh(USER_ID)).willReturn("T1", "T2");
        given(balanceClient.fetch(eq("real"), anyString(), eq("APPKEY"), eq("SECRET"), eq("01234567"), eq("01")))
                .willThrow(new KisTokenRejectedException());

        assertThatThrownBy(() -> service.getBalance(USER_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.INVALID_IB_CREDENTIALS);
        verify(balanceClient, times(2)).fetch(any(), any(), any(), any(), any(), any());
        verify(tokenStore, times(1)).delete(USER_ID, "real", ACCOUNT_ID);
    }

    @Test
    void kisBusinessErrorsPassThroughWithoutRetry() {
        // 레이트리밋·장애는 토큰 문제가 아니다. 재발급해도 소용없으니 그대로 올린다.
        connectedAccount();
        given(tokenRefreshService.refresh(USER_ID)).willReturn("TOKEN-1");
        given(balanceClient.fetch(any(), any(), any(), any(), any(), any()))
                .willThrow(new BusinessException(ErrorCode.IB_RATE_LIMITED));

        assertThatThrownBy(() -> service.getBalance(USER_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.IB_RATE_LIMITED);
        verify(tokenStore, never()).delete(any(), anyString(), any());
        verify(tokenRefreshService, times(1)).refresh(USER_ID);
    }

    @Test
    void unsupportedEncryptionFormatFailsFast() {
        ReflectionTestUtils.setField(account, "encryptionFormatVersion", (short) 2);
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.of(account));

        assertThatThrownBy(() -> service.getBalance(USER_ID)).isInstanceOf(IllegalStateException.class);
        verifyNoInteractions(crypto, balanceClient);
    }

    private void connectedAccount() {
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.of(account));
        given(keyRegistry.getKey("v1")).willReturn(KEY);
        given(crypto.decrypt(eq(KEY), any(), eq(USER_ID), eq(1), eq("real"), eq("01"), eq("v1"),
                eq(CredentialField.APP_KEY))).willReturn("APPKEY");
        given(crypto.decrypt(eq(KEY), any(), eq(USER_ID), eq(1), eq("real"), eq("01"), eq("v1"),
                eq(CredentialField.SECRET_KEY))).willReturn("SECRET");
        given(crypto.decrypt(eq(KEY), any(), eq(USER_ID), eq(1), eq("real"), eq("01"), eq("v1"),
                eq(CredentialField.ACCOUNT_NUMBER))).willReturn("01234567");
    }
}
