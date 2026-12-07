package com.ssafy._dollars.domain.account.service;

import java.util.Arrays;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.domain.investment_bank.entity.Ibs;
import com.ssafy._dollars.domain.investment_bank.repository.IbsRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

@Service
public class AccountQueryService {

    private static final short SUPPORTED_ENCRYPTION_FORMAT_VERSION = 1;

    private final AccountRepository accountRepository;
    private final IbsRepository ibsRepository;
    private final KisCredentialCrypto crypto;
    private final CredentialEncryptionKeyRegistry keyRegistry;

    public AccountQueryService(
            AccountRepository accountRepository,
            IbsRepository ibsRepository,
            KisCredentialCrypto crypto,
            CredentialEncryptionKeyRegistry keyRegistry
    ) {
        this.accountRepository = accountRepository;
        this.ibsRepository = ibsRepository;
        this.crypto = crypto;
        this.keyRegistry = keyRegistry;
    }

    @Transactional(readOnly = true)
    public ConnectedAccountInfo getConnectedAccount(Long userId) {
        validateUserId(userId);

        Account account = accountRepository.findByUserId(userId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        Ibs ibs = ibsRepository.findById(account.getIbId())
                .orElseThrow(() -> new IllegalStateException("investment bank metadata missing"));

        String maskedAccountNumber = decryptAndMaskAccountNumber(account, userId);
        if (ibs.getName() == null || ibs.getCode() == null) {
            throw new IllegalStateException("investment bank metadata incomplete");
        }

        return new ConnectedAccountInfo(
                account.getAccountId(),
                account.getIbId(),
                ibs.getName(),
                ibs.getCode().name(),
                account.getTradingEnvironment(),
                maskedAccountNumber
        );
    }

    private String decryptAndMaskAccountNumber(Account account, Long userId) {
        if (!Short.valueOf(SUPPORTED_ENCRYPTION_FORMAT_VERSION).equals(account.getEncryptionFormatVersion())) {
            throw new IllegalStateException("unsupported credential encryption format");
        }

        byte[] key = keyRegistry.getKey(account.getEncryptionKeyId());
        try {
            String cano = crypto.decrypt(
                    key,
                    account.getEncryptedAccountNumber(),
                    userId,
                    account.getIbId(),
                    account.getTradingEnvironment(),
                    account.getAccountProductCode(),
                    account.getEncryptionKeyId(),
                    CredentialField.ACCOUNT_NUMBER
            );
            return maskAccountNumber(cano, account.getAccountProductCode());
        } finally {
            Arrays.fill(key, (byte) 0);
        }
    }

    private static String maskAccountNumber(String cano, String accountProductCode) {
        if (cano == null || !cano.matches("[0-9]{8}")
                || accountProductCode == null || !accountProductCode.matches("[0-9]{2}")) {
            throw new IllegalStateException("stored account number has invalid format");
        }
        return "****" + cano.substring(4) + '-' + accountProductCode;
    }

    private static void validateUserId(Long userId) {
        if (userId == null || userId <= 0) {
            throw new IllegalArgumentException("userId must be positive");
        }
    }
}
