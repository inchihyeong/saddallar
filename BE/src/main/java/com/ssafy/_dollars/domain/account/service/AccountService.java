package com.ssafy._dollars.domain.account.service;

import java.util.Arrays;
import java.util.Optional;

import org.springframework.stereotype.Service;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.transaction.annotation.Transactional;

import org.hibernate.exception.ConstraintViolationException;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

@Service
public class AccountService {

    private static final short ENCRYPTION_FORMAT_VERSION = 1;
    private static final String ACCOUNT_USER_UNIQUE_CONSTRAINT = "uk_accounts_user";

    private final AccountRepository accountRepository;
    private final KisCredentialCrypto crypto;
    private final CredentialEncryptionKeyRegistry keyRegistry;

    public AccountService(
            AccountRepository accountRepository,
            KisCredentialCrypto crypto,
            CredentialEncryptionKeyRegistry keyRegistry
    ) {
        this.accountRepository = accountRepository;
        this.crypto = crypto;
        this.keyRegistry = keyRegistry;
    }

    @Transactional
    public Account register(
            Long userId,
            Integer ibId,
            String tradingEnvironment,
            String accountProductCode,
            String appKey,
            String secretKey,
            String accountNumber
    ) {
        validateIds(userId, ibId);

        if (accountRepository.existsByUserId(userId)) {
            throw new BusinessException(ErrorCode.ACCOUNT_ALREADY_CONNECTED);
        }

        String encryptionKeyId = keyRegistry.currentKeyId();
        byte[] encryptionKey = keyRegistry.currentKey();
        byte[] encryptedAppKey = null;
        byte[] encryptedSecretKey = null;
        byte[] encryptedAccountNumber = null;

        try {
            encryptedAppKey = crypto.encrypt(
                    encryptionKey,
                    appKey,
                    userId,
                    ibId,
                    tradingEnvironment,
                    accountProductCode,
                    encryptionKeyId,
                    CredentialField.APP_KEY
            );
            encryptedSecretKey = crypto.encrypt(
                    encryptionKey,
                    secretKey,
                    userId,
                    ibId,
                    tradingEnvironment,
                    accountProductCode,
                    encryptionKeyId,
                    CredentialField.SECRET_KEY
            );
            encryptedAccountNumber = crypto.encrypt(
                    encryptionKey,
                    accountNumber,
                    userId,
                    ibId,
                    tradingEnvironment,
                    accountProductCode,
                    encryptionKeyId,
                    CredentialField.ACCOUNT_NUMBER
            );

            Account account = Account.create(
                    userId,
                    ibId,
                    tradingEnvironment,
                    accountProductCode,
                    encryptedAppKey,
                    encryptedSecretKey,
                    encryptedAccountNumber,
                    ENCRYPTION_FORMAT_VERSION,
                    encryptionKeyId
            );

            return saveAccount(account);
        } finally {
            clear(encryptionKey);
            clear(encryptedAppKey);
            clear(encryptedSecretKey);
            clear(encryptedAccountNumber);
        }
    }

    @Transactional(readOnly = true)
    public void ensureNotConnected(Long userId) {
        validateUserId(userId);

        if (accountRepository.existsByUserId(userId)) {
            throw new BusinessException(ErrorCode.ACCOUNT_ALREADY_CONNECTED);
        }
    }

    @Transactional(readOnly = true)
    public boolean isConnected(Long userId) {
        validateUserId(userId);
        return accountRepository.existsByUserId(userId);
    }

    @Transactional
    public Optional<AccountDisconnectTarget> disconnect(Long userId) {
        validateUserId(userId);

        Optional<Account> accountOptional = accountRepository.findByUserId(userId);
        if (accountOptional.isEmpty()) {
            return Optional.empty();
        }

        Account account = accountOptional.get();
        AccountDisconnectTarget target = new AccountDisconnectTarget(
                account.getAccountId(),
                account.getTradingEnvironment()
        );
        accountRepository.delete(account);
        accountRepository.flush();
        return Optional.of(target);
    }

    private Account saveAccount(Account account) {
        try {
            return accountRepository.saveAndFlush(account);
        } catch (DataIntegrityViolationException exception) {
            if (hasConstraint(exception, ACCOUNT_USER_UNIQUE_CONSTRAINT)) {
                throw new BusinessException(ErrorCode.ACCOUNT_ALREADY_CONNECTED);
            }
            throw exception;
        }
    }

    private static boolean hasConstraint(Throwable exception, String constraintName) {
        Throwable current = exception;
        while (current != null) {
            if (current instanceof ConstraintViolationException constraintViolation
                    && constraintName.equals(constraintViolation.getConstraintName())) {
                return true;
            }
            current = current.getCause();
        }
        return false;
    }

    private static void validateIds(Long userId, Integer ibId) {
        validateUserId(userId);
        if (ibId == null || ibId <= 0) {
            throw new IllegalArgumentException("ibId must be positive");
        }
    }

    private static void validateUserId(Long userId) {
        if (userId == null || userId <= 0) {
            throw new IllegalArgumentException("userId must be positive");
        }
    }

    private static void clear(byte[] value) {
        if (value != null) {
            Arrays.fill(value, (byte) 0);
        }
    }
}
