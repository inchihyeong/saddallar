package com.ssafy._dollars.domain.account.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import java.util.Optional;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.domain.investment_bank.entity.IbCode;
import com.ssafy._dollars.domain.investment_bank.entity.Ibs;
import com.ssafy._dollars.domain.investment_bank.repository.IbsRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

@ExtendWith(MockitoExtension.class)
class AccountQueryServiceTest {

    private static final Long USER_ID = 42L;
    private static final Integer ACCOUNT_ID = 100;
    private static final Integer IB_ID = 1;
    private static final String ENVIRONMENT = "real";
    private static final String PRODUCT_CODE = "01";
    private static final String KEY_ID = "v1";
    private static final byte[] KEY = new byte[32];
    private static final byte[] ENCRYPTED_ACCOUNT_NUMBER = new byte[]{1, 2, 3};

    @Mock
    AccountRepository accountRepository;

    @Mock
    IbsRepository ibsRepository;

    @Mock
    KisCredentialCrypto crypto;

    @Mock
    CredentialEncryptionKeyRegistry keyRegistry;

    @Mock
    Account account;

    @Mock
    Ibs ibs;

    @Test
    void returnsMaskedConnectedAccountMetadataAndDecryptsOnlyCano() {
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.of(account));
        given(account.getAccountId()).willReturn(ACCOUNT_ID);
        given(account.getIbId()).willReturn(IB_ID);
        given(account.getTradingEnvironment()).willReturn(ENVIRONMENT);
        given(account.getAccountProductCode()).willReturn(PRODUCT_CODE);
        given(account.getEncryptionFormatVersion()).willReturn((short) 1);
        given(account.getEncryptionKeyId()).willReturn(KEY_ID);
        given(account.getEncryptedAccountNumber()).willReturn(ENCRYPTED_ACCOUNT_NUMBER);
        given(ibsRepository.findById(IB_ID)).willReturn(Optional.of(ibs));
        given(ibs.getName()).willReturn("한국투자증권");
        given(ibs.getCode()).willReturn(IbCode.KIS);
        given(keyRegistry.getKey(KEY_ID)).willReturn(KEY.clone());
        given(crypto.decrypt(
                any(byte[].class),
                any(byte[].class),
                eq(USER_ID),
                eq(IB_ID),
                eq(ENVIRONMENT),
                eq(PRODUCT_CODE),
                eq(KEY_ID),
                eq(CredentialField.ACCOUNT_NUMBER)
        )).willReturn("00123456");

        ConnectedAccountInfo result = new AccountQueryService(
                accountRepository, ibsRepository, crypto, keyRegistry
        ).getConnectedAccount(USER_ID);

        assertThat(result).isEqualTo(new ConnectedAccountInfo(
                ACCOUNT_ID, IB_ID, "한국투자증권", "KIS", ENVIRONMENT, "****3456-01"
        ));
        verify(crypto).decrypt(
                any(byte[].class),
                any(byte[].class),
                eq(USER_ID),
                eq(IB_ID),
                eq(ENVIRONMENT),
                eq(PRODUCT_CODE),
                eq(KEY_ID),
                eq(CredentialField.ACCOUNT_NUMBER)
        );
        verify(crypto, never()).decrypt(
                any(byte[].class),
                any(byte[].class),
                eq(USER_ID),
                eq(IB_ID),
                eq(ENVIRONMENT),
                eq(PRODUCT_CODE),
                eq(KEY_ID),
                eq(CredentialField.APP_KEY)
        );
        verify(crypto, never()).decrypt(
                any(byte[].class),
                any(byte[].class),
                eq(USER_ID),
                eq(IB_ID),
                eq(ENVIRONMENT),
                eq(PRODUCT_CODE),
                eq(KEY_ID),
                eq(CredentialField.SECRET_KEY)
        );
    }

    @Test
    void returnsResourceNotFoundWhenAccountDoesNotExist() {
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.empty());

        assertThatThrownBy(() -> service().getConnectedAccount(USER_ID))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.RESOURCE_NOT_FOUND));

        verifyNoInteractions(ibsRepository, crypto, keyRegistry);
    }

    @Test
    void failsWithInternalIntegrityErrorWhenIbsMetadataIsMissing() {
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.of(account));
        given(account.getIbId()).willReturn(IB_ID);
        given(ibsRepository.findById(IB_ID)).willReturn(Optional.empty());

        assertThatThrownBy(() -> service().getConnectedAccount(USER_ID))
                .isInstanceOf(IllegalStateException.class)
                .hasMessage("investment bank metadata missing");

        verifyNoInteractions(crypto, keyRegistry);
    }

    @Test
    void rejectsUnsupportedEncryptionVersionBeforeDecrypting() {
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.of(account));
        given(account.getIbId()).willReturn(IB_ID);
        given(ibsRepository.findById(IB_ID)).willReturn(Optional.of(ibs));
        given(account.getEncryptionFormatVersion()).willReturn((short) 99);

        assertThatThrownBy(() -> service().getConnectedAccount(USER_ID))
                .isInstanceOf(IllegalStateException.class)
                .hasMessage("unsupported credential encryption format");

        verifyNoInteractions(crypto, keyRegistry);
    }

    @Test
    void rejectsInvalidDecryptedCanoInsteadOfReturningIt() {
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.of(account));
        given(account.getIbId()).willReturn(IB_ID);
        given(account.getTradingEnvironment()).willReturn(ENVIRONMENT);
        given(account.getAccountProductCode()).willReturn(PRODUCT_CODE);
        given(account.getEncryptionFormatVersion()).willReturn((short) 1);
        given(account.getEncryptionKeyId()).willReturn(KEY_ID);
        given(account.getEncryptedAccountNumber()).willReturn(ENCRYPTED_ACCOUNT_NUMBER);
        given(ibsRepository.findById(IB_ID)).willReturn(Optional.of(ibs));
        given(keyRegistry.getKey(KEY_ID)).willReturn(KEY.clone());
        given(crypto.decrypt(any(), any(), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT), eq(PRODUCT_CODE),
                eq(KEY_ID), eq(CredentialField.ACCOUNT_NUMBER))).willReturn("123");

        assertThatThrownBy(() -> service().getConnectedAccount(USER_ID))
                .isInstanceOf(IllegalStateException.class)
                .hasMessage("stored account number has invalid format");
    }

    private AccountQueryService service() {
        return new AccountQueryService(accountRepository, ibsRepository, crypto, keyRegistry);
    }
}
