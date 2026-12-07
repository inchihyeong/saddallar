package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.domain.account.service.KisTokenRefreshService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import com.ssafy._dollars.domain.investment_bank.client.BrokerOrderInquiryResult;
import com.ssafy._dollars.domain.investment_bank.client.KisOrderInquiryRestClient;
import com.ssafy._dollars.domain.investment_bank.entity.IbCode;
import com.ssafy._dollars.domain.investment_bank.repository.IbsRepository;
import com.ssafy._dollars.domain.order.reconciliation.ReconciliationContext;
import org.springframework.stereotype.Service;

import java.util.Arrays;

/** Bridges stored account credentials/token infrastructure to the read-only KIS inquiry client. */
@Service
public class OrderReconciliationReadService {

    private static final short SUPPORTED_ENCRYPTION_FORMAT_VERSION = 1;

    private final AccountRepository accountRepository;
    private final IbsRepository ibsRepository;
    private final CredentialEncryptionKeyRegistry keyRegistry;
    private final KisCredentialCrypto crypto;
    private final KisTokenRefreshService tokenRefreshService;
    private final KisOrderInquiryRestClient inquiryClient;

    public OrderReconciliationReadService(
            AccountRepository accountRepository,
            IbsRepository ibsRepository,
            CredentialEncryptionKeyRegistry keyRegistry,
            KisCredentialCrypto crypto,
            KisTokenRefreshService tokenRefreshService,
            KisOrderInquiryRestClient inquiryClient
    ) {
        this.accountRepository = accountRepository;
        this.ibsRepository = ibsRepository;
        this.keyRegistry = keyRegistry;
        this.crypto = crypto;
        this.tokenRefreshService = tokenRefreshService;
        this.inquiryClient = inquiryClient;
    }

    public BrokerOrderInquiryResult inquire(ReconciliationContext context) {
        if (context.externalOrderId() == null || context.externalOrderId().isBlank()) {
            return new BrokerOrderInquiryResult.MissingExternalOrderId(context.orderId());
        }
        if (!"KIS".equals(context.brokerCode())) {
            return new BrokerOrderInquiryResult.Unsupported("UNSUPPORTED_BROKER", 0);
        }
        Account account = accountRepository.findById(context.accountId()).orElse(null);
        if (account == null) {
            return new BrokerOrderInquiryResult.LocalFailure("ACCOUNT_NOT_AVAILABLE");
        }
        if (!context.environment().equals(account.getTradingEnvironment())) {
            return new BrokerOrderInquiryResult.LocalFailure("ACCOUNT_ENVIRONMENT_MISMATCH");
        }
        if (!ibsRepository.findById(account.getIbId()).map(ibs -> ibs.getCode() == IbCode.KIS).orElse(false)) {
            return new BrokerOrderInquiryResult.Unsupported("UNSUPPORTED_ACCOUNT_BROKER", 0);
        }
        if (account.getEncryptionFormatVersion() == null
                || account.getEncryptionFormatVersion() != SUPPORTED_ENCRYPTION_FORMAT_VERSION) {
            return new BrokerOrderInquiryResult.LocalFailure("CREDENTIAL_FORMAT_UNSUPPORTED");
        }

        byte[] key;
        byte[] encryptedAppKey = account.getEncryptedAppKey();
        byte[] encryptedSecretKey = account.getEncryptedSecretKey();
        byte[] encryptedAccountNumber = account.getEncryptedAccountNumber();
        try {
            key = keyRegistry.getKey(account.getEncryptionKeyId());
        } catch (BusinessException | IllegalArgumentException | IllegalStateException exception) {
            wipe(encryptedAppKey, encryptedSecretKey, encryptedAccountNumber);
            return new BrokerOrderInquiryResult.LocalFailure("CREDENTIAL_KEY_UNAVAILABLE");
        }
        try {
            String appKey;
            String secretKey;
            String accountNumber;
            try {
                appKey = crypto.decrypt(key, encryptedAppKey, account.getUserId(), account.getIbId(),
                        account.getTradingEnvironment(), account.getAccountProductCode(), account.getEncryptionKeyId(),
                        CredentialField.APP_KEY);
                secretKey = crypto.decrypt(key, encryptedSecretKey, account.getUserId(), account.getIbId(),
                        account.getTradingEnvironment(), account.getAccountProductCode(), account.getEncryptionKeyId(),
                        CredentialField.SECRET_KEY);
                accountNumber = crypto.decrypt(key, encryptedAccountNumber, account.getUserId(), account.getIbId(),
                        account.getTradingEnvironment(), account.getAccountProductCode(), account.getEncryptionKeyId(),
                        CredentialField.ACCOUNT_NUMBER);
            } catch (IllegalArgumentException | IllegalStateException exception) {
                return new BrokerOrderInquiryResult.LocalFailure("ACCOUNT_CREDENTIALS_UNAVAILABLE");
            }

            String token;
            try {
                token = tokenRefreshService.refresh(account.getUserId());
            } catch (BusinessException exception) {
                return new BrokerOrderInquiryResult.LocalFailure(tokenRefreshFailureCode(exception.getErrorCode()));
            }
            return inquiryClient.inquire(context, token, appKey, secretKey, accountNumber,
                    account.getAccountProductCode());
        } finally {
            Arrays.fill(key, (byte) 0);
            wipe(encryptedAppKey, encryptedSecretKey, encryptedAccountNumber);
        }
    }

    private static String tokenRefreshFailureCode(ErrorCode errorCode) {
        return switch (errorCode) {
            case RESOURCE_NOT_FOUND -> "ACCOUNT_NOT_AVAILABLE";
            case TOKEN_REFRESH_UNAVAILABLE, SERVICE_UNAVAILABLE, IB_UNAVAILABLE ->
                    "TOKEN_REFRESH_UNAVAILABLE";
            case IB_RATE_LIMITED -> "TOKEN_REFRESH_RATE_LIMITED";
            case INVALID_IB_CREDENTIALS, INVALID_IB_ACCOUNT -> "ACCOUNT_CREDENTIALS_UNAVAILABLE";
            default -> "TOKEN_REFRESH_" + errorCode.name();
        };
    }

    private static void wipe(byte[]... values) {
        for (byte[] value : values) {
            if (value != null) {
                Arrays.fill(value, (byte) 0);
            }
        }
    }
}
