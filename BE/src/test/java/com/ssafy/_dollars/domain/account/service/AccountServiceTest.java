package com.ssafy._dollars.domain.account.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import java.nio.charset.StandardCharsets;
import java.sql.SQLException;
import java.util.Optional;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DataIntegrityViolationException;
import org.hibernate.exception.ConstraintViolationException;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

@ExtendWith(MockitoExtension.class)
class AccountServiceTest {

    private static final Long USER_ID = 2001L;
    private static final Integer IB_ID = 1;
    private static final String ENVIRONMENT = "demo";
    private static final String PRODUCT_CODE = "01";
    private static final String APP_KEY = "TEST_APP_KEY";
    private static final String SECRET_KEY = "TEST_SECRET_KEY";
    private static final String ACCOUNT_NUMBER = "01234567";
    private static final String KEY_ID = "v1";
    private static final byte[] TEST_KEY = new byte[32];
    private static final byte[] ENCRYPTED_APP_KEY = new byte[]{1, 2, 3};
    private static final byte[] ENCRYPTED_SECRET_KEY = new byte[]{4, 5, 6};
    private static final byte[] ENCRYPTED_ACCOUNT_NUMBER = new byte[36];

    @Mock
    AccountRepository accountRepository;

    @Mock
    KisCredentialCrypto crypto;

    @Mock
    CredentialEncryptionKeyRegistry keyRegistry;

    @Test
    void register_encryptsThreeFieldsAndSavesAccount() {
        AccountService accountService = new AccountService(accountRepository, crypto, keyRegistry);
        given(accountRepository.existsByUserId(USER_ID)).willReturn(false);
        given(keyRegistry.currentKeyId()).willReturn(KEY_ID);
        given(keyRegistry.currentKey()).willReturn(TEST_KEY.clone());
        given(crypto.encrypt(any(), eq(APP_KEY), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT),
                eq(PRODUCT_CODE), eq(KEY_ID), eq(CredentialField.APP_KEY)))
                .willReturn(ENCRYPTED_APP_KEY.clone());
        given(crypto.encrypt(any(), eq(SECRET_KEY), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT),
                eq(PRODUCT_CODE), eq(KEY_ID), eq(CredentialField.SECRET_KEY)))
                .willReturn(ENCRYPTED_SECRET_KEY.clone());
        given(crypto.encrypt(any(), eq(ACCOUNT_NUMBER), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT),
                eq(PRODUCT_CODE), eq(KEY_ID), eq(CredentialField.ACCOUNT_NUMBER)))
                .willReturn(ENCRYPTED_ACCOUNT_NUMBER.clone());
        given(accountRepository.saveAndFlush(any(Account.class))).willAnswer(invocation -> invocation.getArgument(0));

        Account saved = accountService.register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        );

        ArgumentCaptor<Account> accountCaptor = ArgumentCaptor.forClass(Account.class);
        verify(accountRepository).saveAndFlush(accountCaptor.capture());
        verify(crypto).encrypt(any(), eq(APP_KEY), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT),
                eq(PRODUCT_CODE), eq(KEY_ID), eq(CredentialField.APP_KEY));
        verify(crypto).encrypt(any(), eq(SECRET_KEY), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT),
                eq(PRODUCT_CODE), eq(KEY_ID), eq(CredentialField.SECRET_KEY));
        verify(crypto).encrypt(any(), eq(ACCOUNT_NUMBER), eq(USER_ID), eq(IB_ID), eq(ENVIRONMENT),
                eq(PRODUCT_CODE), eq(KEY_ID), eq(CredentialField.ACCOUNT_NUMBER));

        Account captured = accountCaptor.getValue();
        assertThat(saved).isSameAs(captured);
        assertThat(captured.getUserId()).isEqualTo(USER_ID);
        assertThat(captured.getIbId()).isEqualTo(IB_ID);
        assertThat(captured.getTradingEnvironment()).isEqualTo(ENVIRONMENT);
        assertThat(captured.getAccountProductCode()).isEqualTo(PRODUCT_CODE);
        assertThat(captured.getEncryptionFormatVersion()).isEqualTo((short) 1);
        assertThat(captured.getEncryptionKeyId()).isEqualTo(KEY_ID);
        assertThat(captured.getEncryptedAppKey()).containsExactly(ENCRYPTED_APP_KEY);
        assertThat(captured.getEncryptedSecretKey()).containsExactly(ENCRYPTED_SECRET_KEY);
        assertThat(captured.getEncryptedAccountNumber()).containsExactly(ENCRYPTED_ACCOUNT_NUMBER);
        assertThat(captured.getEncryptedAppKey())
                .isNotEqualTo(APP_KEY.getBytes(StandardCharsets.UTF_8));
        assertThat(captured.getEncryptedSecretKey())
                .isNotEqualTo(SECRET_KEY.getBytes(StandardCharsets.UTF_8));
        assertThat(captured.getEncryptedAccountNumber())
                .isNotEqualTo(ACCOUNT_NUMBER.getBytes(StandardCharsets.UTF_8));
    }

    @Test
    void registerRejectsDuplicateUserBeforeEncryption() {
        AccountService accountService = new AccountService(accountRepository, crypto, keyRegistry);
        given(accountRepository.existsByUserId(USER_ID)).willReturn(true);

        assertThatThrownBy(() -> accountService.register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        ))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ACCOUNT_ALREADY_CONNECTED);

        verify(accountRepository, never()).saveAndFlush(any(Account.class));
        verifyNoInteractions(crypto, keyRegistry);
    }

    @Test
    void registerDoesNotSaveWhenCredentialValidationFails() {
        AccountService accountService = new AccountService(accountRepository, new KisCredentialCrypto(), keyRegistry);
        given(accountRepository.existsByUserId(USER_ID)).willReturn(false);
        given(keyRegistry.currentKeyId()).willReturn(KEY_ID);
        given(keyRegistry.currentKey()).willReturn(TEST_KEY.clone());

        assertThatThrownBy(() -> accountService.register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, "123"
        ))
                .isInstanceOf(IllegalArgumentException.class);

        verify(accountRepository, never()).saveAndFlush(any(Account.class));
    }

    @Test
    void ensureNotConnectedRejectsExistingAccountBeforeAnyExternalWork() {
        AccountService accountService = new AccountService(accountRepository, crypto, keyRegistry);
        given(accountRepository.existsByUserId(USER_ID)).willReturn(true);

        assertThatThrownBy(() -> accountService.ensureNotConnected(USER_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ACCOUNT_ALREADY_CONNECTED);

        verifyNoInteractions(crypto, keyRegistry);
    }

    @Test
    void registerMapsTheUserUniqueConstraintRaceToAlreadyConnected() {
        AccountService accountService = new AccountService(accountRepository, crypto, keyRegistry);
        given(accountRepository.existsByUserId(USER_ID)).willReturn(false);
        given(keyRegistry.currentKeyId()).willReturn(KEY_ID);
        given(keyRegistry.currentKey()).willReturn(TEST_KEY.clone());
        given(accountRepository.saveAndFlush(any(Account.class))).willThrow(
                new DataIntegrityViolationException(
                        "duplicate account",
                        new ConstraintViolationException(
                                "duplicate account",
                                new SQLException("duplicate"),
                                "insert into accounts",
                                "uk_accounts_user"
                        )
                )
        );

        assertThatThrownBy(() -> accountService.register(
                USER_ID, IB_ID, ENVIRONMENT, PRODUCT_CODE, APP_KEY, SECRET_KEY, ACCOUNT_NUMBER
        ))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.ACCOUNT_ALREADY_CONNECTED)
                );
    }

    @Test
    void disconnectDeletesAccountAndReturnsOnlyCacheCleanupTarget() {
        AccountService accountService = new AccountService(accountRepository, crypto, keyRegistry);
        Account account = org.mockito.Mockito.mock(Account.class);
        given(account.getAccountId()).willReturn(100);
        given(account.getTradingEnvironment()).willReturn(ENVIRONMENT);
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.of(account));

        Optional<AccountDisconnectTarget> result = accountService.disconnect(USER_ID);

        assertThat(result).contains(new AccountDisconnectTarget(100, ENVIRONMENT));
        verify(accountRepository).delete(account);
        verify(accountRepository).flush();
        verifyNoInteractions(crypto, keyRegistry);
    }

    @Test
    void disconnectReturnsEmptyWhenAccountDoesNotExist() {
        AccountService accountService = new AccountService(accountRepository, crypto, keyRegistry);
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.empty());

        assertThat(accountService.disconnect(USER_ID)).isEmpty();

        verify(accountRepository, never()).delete(any(Account.class));
        verify(accountRepository, never()).flush();
    }
}
