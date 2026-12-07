package com.ssafy._dollars.domain.account.service;

import org.springframework.stereotype.Service;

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

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

/**
 * 마이페이지 잔고·보유 종목. 계좌 행 → 복호화 → 토큰 → KIS 순으로 조립한다.
 *
 * <p>🔒 복호화된 앱키·시크릿·계좌번호는 이 메서드의 지역변수로만 살고, 반환값·로그·
 * 예외 어디에도 들어가지 않는다. {@code Account} 엔티티는 {@code @Getter} 만 있어
 * {@code toString} 으로도 새지 않는다 — {@code @Data}·{@code @ToString} 을 붙이지 말 것.</p>
 *
 * <p>💰 토큰 재시도는 <b>한 번</b>이다. KIS 가 토큰을 거부하면 캐시를 지우고 재발급해
 * 다시 부른다. 두 번째도 거부되면 사용자 오류로 바꾼다 — 계속 돌면 KIS 발급 제한
 * (24시간 1회)에 걸리고, 그 뒤엔 모든 사용자가 막힌다.</p>
 */
@Service
@Slf4j
@RequiredArgsConstructor
public class AccountBalanceService {

    private static final short SUPPORTED_ENCRYPTION_FORMAT_VERSION = 1;

    private final AccountRepository accountRepository;
    private final CredentialEncryptionKeyRegistry keyRegistry;
    private final KisCredentialCrypto crypto;
    private final KisTokenRefreshService tokenRefreshService;
    private final KisTokenStore tokenStore;
    private final KisBalanceClient balanceClient;

    /**
     * 💰 의도적으로 {@code @Transactional} 이 없다. 여기서 트랜잭션을 열면 KIS HTTP 호출
     * (read-timeout 10초)이 끝날 때까지 DB 커넥션을 잡는다. 동시 요청 몇 개면 풀이 마르고
     * 잔고와 무관한 API 까지 같이 멈춘다. DB 접근은 {@code findByUserId} 한 번뿐이고
     * 그건 Spring Data 가 자체 트랜잭션으로 감싼다.
     */
    public KisBalanceSnapshot getBalance(Long userId) {
        Account account = accountRepository.findByUserId(userId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));

        if (account.getEncryptionFormatVersion() == null
                || account.getEncryptionFormatVersion() != SUPPORTED_ENCRYPTION_FORMAT_VERSION) {
            throw new IllegalStateException("unsupported credential encryption format");
        }

        byte[] key = keyRegistry.getKey(account.getEncryptionKeyId());
        String appKey = decrypt(key, account, account.getEncryptedAppKey(), CredentialField.APP_KEY);
        String secretKey = decrypt(key, account, account.getEncryptedSecretKey(), CredentialField.SECRET_KEY);
        String accountNumber = decrypt(key, account, account.getEncryptedAccountNumber(), CredentialField.ACCOUNT_NUMBER);

        // refresh() 는 캐시 HIT 면 그대로 돌려주고 MISS 면 single-flight 로 발급한다.
        String token = tokenRefreshService.refresh(userId);
        try {
            return fetch(account, token, appKey, secretKey, accountNumber);
        } catch (KisTokenRejectedException first) {
            // 캐시에 남은 토큰을 KIS 가 거부했다 — TTL 이 KIS 만료보다 5분 짧아 드문 경로지만,
            // 다른 곳에서 폐기됐을 수 있다. 캐시를 비우고 새로 받아 한 번만 다시 간다.
            log.atInfo()
                    .addKeyValue("event", "kis_token_rejected_retry")
                    .addKeyValue("userId", userId)
                    .log("KIS rejected cached token; refreshing once");
            tokenStore.delete(userId, account.getTradingEnvironment(), account.getAccountId());
            String fresh = tokenRefreshService.refresh(userId);
            try {
                return fetch(account, fresh, appKey, secretKey, accountNumber);
            } catch (KisTokenRejectedException second) {
                log.atWarn()
                        .addKeyValue("event", "kis_token_rejected_twice")
                        .addKeyValue("userId", userId)
                        .log("KIS rejected a freshly issued token");
                throw new BusinessException(ErrorCode.INVALID_IB_CREDENTIALS);
            }
        }
    }

    private KisBalanceSnapshot fetch(
            Account account, String token, String appKey, String secretKey, String accountNumber
    ) {
        return balanceClient.fetch(
                account.getTradingEnvironment(),
                token,
                appKey,
                secretKey,
                accountNumber,
                account.getAccountProductCode()
        );
    }

    private String decrypt(byte[] key, Account account, byte[] stored, CredentialField field) {
        return crypto.decrypt(
                key,
                stored,
                account.getUserId(),
                account.getIbId(),
                account.getTradingEnvironment(),
                account.getAccountProductCode(),
                account.getEncryptionKeyId(),
                field
        );
    }
}
