package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.domain.account.service.KisTokenRefreshService;
import com.ssafy._dollars.domain.investment_bank.client.BrokerOrderInquiryResult;
import com.ssafy._dollars.domain.investment_bank.client.KisOrderInquiryRestClient;
import com.ssafy._dollars.domain.investment_bank.entity.IbCode;
import com.ssafy._dollars.domain.investment_bank.entity.Ibs;
import com.ssafy._dollars.domain.investment_bank.repository.IbsRepository;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.reconciliation.ReconciliationContext;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class OrderReconciliationReadServiceTest {

    @Test
    void reusesStoredCredentialDecryptionAndExistingTokenRefreshWithoutRetry() {
        Fixture fixture = fixture();
        ReconciliationContext context = context();
        BrokerOrderInquiryResult expected = new BrokerOrderInquiryResult.NotFound(context.queryTradeDate(), 1);
        when(fixture.client.inquire(context, "token", "app", "secret", "account", "01")).thenReturn(expected);

        assertThat(fixture.service.inquire(context)).isSameAs(expected);

        verify(fixture.tokenRefresh).refresh(99L);
        verify(fixture.client).inquire(context, "token", "app", "secret", "account", "01");
    }

    @Test
    void tokenRefreshBusinessExceptionIsReturnedAsTypedLocalFailure() {
        Fixture fixture = fixture();
        when(fixture.tokenRefresh.refresh(99L)).thenThrow(new BusinessException(ErrorCode.TOKEN_REFRESH_UNAVAILABLE));

        assertThat(fixture.service.inquire(context()))
                .isEqualTo(new BrokerOrderInquiryResult.LocalFailure("TOKEN_REFRESH_UNAVAILABLE"));
        verify(fixture.client, never()).inquire(any(), any(), any(), any(), any(), any());
    }

    @Test
    void tokenRefreshRateLimitKeepsItsDistinctTypedReason() {
        Fixture fixture = fixture();
        when(fixture.tokenRefresh.refresh(99L)).thenThrow(new BusinessException(ErrorCode.IB_RATE_LIMITED));

        assertThat(fixture.service.inquire(context()))
                .isEqualTo(new BrokerOrderInquiryResult.LocalFailure("TOKEN_REFRESH_RATE_LIMITED"));
    }

    @Test
    void unexpectedTokenRefreshRuntimeExceptionIsNotSwallowed() {
        Fixture fixture = fixture();
        when(fixture.tokenRefresh.refresh(99L)).thenThrow(new IllegalStateException("programmer defect"));

        assertThatThrownBy(() -> fixture.service.inquire(context()))
                .isInstanceOf(IllegalStateException.class)
                .hasMessage("programmer defect");
    }

    @Test
    void environmentMismatchFailsBeforeTokenOrBrokerCall() {
        AccountRepository accounts = mock(AccountRepository.class);
        IbsRepository ibsRepository = mock(IbsRepository.class);
        KisOrderInquiryRestClient client = mock(KisOrderInquiryRestClient.class);
        Account account = mock(Account.class);
        when(accounts.findById(7)).thenReturn(Optional.of(account));
        when(account.getTradingEnvironment()).thenReturn("demo");
        OrderReconciliationReadService service = new OrderReconciliationReadService(
                accounts, ibsRepository, mock(CredentialEncryptionKeyRegistry.class), mock(KisCredentialCrypto.class),
                mock(KisTokenRefreshService.class), client);

        assertThat(service.inquire(context())).isEqualTo(new BrokerOrderInquiryResult.LocalFailure("ACCOUNT_ENVIRONMENT_MISMATCH"));
        verify(client, never()).inquire(any(), any(), any(), any(), any(), any());
    }

    private static Fixture fixture() {
        AccountRepository accounts = mock(AccountRepository.class);
        IbsRepository ibsRepository = mock(IbsRepository.class);
        CredentialEncryptionKeyRegistry keyRegistry = mock(CredentialEncryptionKeyRegistry.class);
        KisCredentialCrypto crypto = mock(KisCredentialCrypto.class);
        KisTokenRefreshService tokenRefresh = mock(KisTokenRefreshService.class);
        KisOrderInquiryRestClient client = mock(KisOrderInquiryRestClient.class);
        Account account = mock(Account.class);
        Ibs ibs = mock(Ibs.class);
        when(accounts.findById(7)).thenReturn(Optional.of(account));
        when(account.getTradingEnvironment()).thenReturn("real");
        when(account.getIbId()).thenReturn(1);
        when(account.getEncryptionFormatVersion()).thenReturn((short) 1);
        when(account.getEncryptionKeyId()).thenReturn("v1");
        when(account.getUserId()).thenReturn(99L);
        when(account.getAccountProductCode()).thenReturn("01");
        when(account.getEncryptedAppKey()).thenReturn(new byte[]{1});
        when(account.getEncryptedSecretKey()).thenReturn(new byte[]{2});
        when(account.getEncryptedAccountNumber()).thenReturn(new byte[]{3});
        when(ibsRepository.findById(1)).thenReturn(Optional.of(ibs));
        when(ibs.getCode()).thenReturn(IbCode.KIS);
        when(keyRegistry.getKey("v1")).thenReturn(new byte[32]);
        when(crypto.decrypt(any(), any(), eq(99L), eq(1), eq("real"), eq("01"), eq("v1"), any(CredentialField.class)))
                .thenAnswer(invocation -> switch ((CredentialField) invocation.getArgument(7)) {
                    case APP_KEY -> "app";
                    case SECRET_KEY -> "secret";
                    case ACCOUNT_NUMBER -> "account";
                });
        when(tokenRefresh.refresh(99L)).thenReturn("token");
        OrderReconciliationReadService service = new OrderReconciliationReadService(
                accounts, ibsRepository, keyRegistry, crypto, tokenRefresh, client);
        return new Fixture(service, tokenRefresh, client);
    }

    private record Fixture(
            OrderReconciliationReadService service,
            KisTokenRefreshService tokenRefresh,
            KisOrderInquiryRestClient client
    ) { }

    private static ReconciliationContext context() {
        return new ReconciliationContext(41L, 7, "real", "KIS", LocalDate.of(2026, 9, 22), null,
                "0000001234", "005930", OrderSide.BUY, OrderType.LIMIT, 10L, 70_000L,
                OrderStatus.SUBMITTED, 0L, 0L, null, null);
    }
}
