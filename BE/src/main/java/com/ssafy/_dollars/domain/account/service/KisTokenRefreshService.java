package com.ssafy._dollars.domain.account.service;

import java.time.Duration;
import java.util.Arrays;
import java.util.Objects;
import java.util.Optional;
import java.util.concurrent.ThreadLocalRandom;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import com.ssafy._dollars.domain.account.coordination.LocalTokenRefreshSingleFlight;
import com.ssafy._dollars.domain.account.coordination.UserKisOperationCoordinator;
import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationException;
import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.DecryptedIbCredentials;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.domain.account.resilience.KisValidationResilienceExecutor;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheExecutionResult;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;
import com.ssafy._dollars.domain.account.token.KisTokenCacheReadResult;
import com.ssafy._dollars.domain.account.token.KisTokenStore;
import com.ssafy._dollars.domain.investment_bank.client.IbToken;
import com.ssafy._dollars.domain.investment_bank.service.IbsService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import lombok.extern.slf4j.Slf4j;

@Service
@Slf4j
public class KisTokenRefreshService {

    private static final short SUPPORTED_ENCRYPTION_FORMAT_VERSION = 1;
    private static final long JITTER_MILLIS = 25L;

    private final AccountRepository accountRepository;
    private final KisTokenStore tokenStore;
    private final KisCredentialCrypto crypto;
    private final CredentialEncryptionKeyRegistry keyRegistry;
    private final IbsService ibsService;
    private final KisValidationResilienceExecutor kisResilience;
    private final RedisTokenCacheResilienceExecutor redisResilience;
    private final LocalTokenRefreshSingleFlight singleFlight;
    private final UserKisOperationCoordinator coordinator;
    private final MeterRegistry meterRegistry;
    private final Duration lockWaitDuration;
    private final Duration pollInterval;

    @Autowired
    public KisTokenRefreshService(
            AccountRepository accountRepository,
            KisTokenStore tokenStore,
            KisCredentialCrypto crypto,
            CredentialEncryptionKeyRegistry keyRegistry,
            IbsService ibsService,
            KisValidationResilienceExecutor kisResilience,
            RedisTokenCacheResilienceExecutor redisResilience,
            LocalTokenRefreshSingleFlight singleFlight,
            UserKisOperationCoordinator coordinator,
            MeterRegistry meterRegistry,
            @Value("${account.token-refresh.lock-wait-duration:2s}") Duration lockWaitDuration,
            @Value("${account.token-refresh.poll-interval:100ms}") Duration pollInterval
    ) {
        this(accountRepository, tokenStore, crypto, keyRegistry, ibsService, kisResilience, redisResilience,
                singleFlight, coordinator, meterRegistry, lockWaitDuration, pollInterval, true);
    }

    KisTokenRefreshService(
            AccountRepository accountRepository,
            KisTokenStore tokenStore,
            KisCredentialCrypto crypto,
            CredentialEncryptionKeyRegistry keyRegistry,
            IbsService ibsService,
            KisValidationResilienceExecutor kisResilience,
            RedisTokenCacheResilienceExecutor redisResilience,
            LocalTokenRefreshSingleFlight singleFlight,
            UserKisOperationCoordinator coordinator,
            MeterRegistry meterRegistry,
            Duration lockWaitDuration,
            Duration pollInterval,
            boolean ignored
    ) {
        this.accountRepository = Objects.requireNonNull(accountRepository, "accountRepository must not be null");
        this.tokenStore = Objects.requireNonNull(tokenStore, "tokenStore must not be null");
        this.crypto = Objects.requireNonNull(crypto, "crypto must not be null");
        this.keyRegistry = Objects.requireNonNull(keyRegistry, "keyRegistry must not be null");
        this.ibsService = Objects.requireNonNull(ibsService, "ibsService must not be null");
        this.kisResilience = Objects.requireNonNull(kisResilience, "kisResilience must not be null");
        this.redisResilience = Objects.requireNonNull(redisResilience, "redisResilience must not be null");
        this.singleFlight = Objects.requireNonNull(singleFlight, "singleFlight must not be null");
        this.coordinator = Objects.requireNonNull(coordinator, "coordinator must not be null");
        this.meterRegistry = Objects.requireNonNull(meterRegistry, "meterRegistry must not be null");
        this.lockWaitDuration = requireNonNegative(lockWaitDuration, "lockWaitDuration");
        this.pollInterval = requireNonNegative(pollInterval, "pollInterval");
    }

    public String refresh(Long userId) {
        validateUserId(userId);
        Account account = loadAccount(userId);
        KisTokenCacheReadResult cached = readCache(userId, account);
        if (cached.status() == KisTokenCacheReadResult.Status.HIT) {
            logCacheEvent("token_cache_hit", "INFO");
            return cached.accessToken();
        }
        if (cached.status() == KisTokenCacheReadResult.Status.UNAVAILABLE) {
            logCacheEvent("token_cache_unavailable", "WARN");
            throw unavailable();
        }
        logCacheEvent("token_cache_miss", "DEBUG");
        return singleFlight.execute(userId, () -> refreshAfterLocalLeader(userId));
    }

    private String refreshAfterLocalLeader(Long userId) {
        long deadline = System.nanoTime() + lockWaitDuration.toNanos();
        while (true) {
            Optional<String> result;
            try {
                result = coordinator.tryExecute(userId, () -> refreshUnderLock(userId));
            } catch (UserKisCoordinationException exception) {
                Counter.builder("kis.token_refresh")
                        .tag("result", "failure")
                        .tag("reason", exception.reason().name())
                        .register(meterRegistry)
                        .increment();
                log.atWarn()
                        .addKeyValue("event", "token_refresh_coordination_failed")
                        .addKeyValue("reason", exception.reason())
                        .log("Token refresh coordination is unavailable");
                throw unavailable();
            }
            if (result.isPresent()) {
                return result.get();
            }

            Account account = loadAccount(userId);
            KisTokenCacheReadResult cached = readCache(userId, account);
            if (cached.status() == KisTokenCacheReadResult.Status.HIT) {
                logCacheEvent("token_cache_hit", "INFO");
                return cached.accessToken();
            }
            if (cached.status() == KisTokenCacheReadResult.Status.UNAVAILABLE) {
                logCacheEvent("token_cache_unavailable", "WARN");
                throw unavailable();
            }
            if (System.nanoTime() >= deadline) {
                Counter.builder("kis.token_refresh").tag("result", "failure")
                        .tag("reason", "TOKEN_REFRESH_WAIT_TIMEOUT").register(meterRegistry).increment();
                log.atWarn().addKeyValue("event", "token_refresh_wait_timeout")
                        .log("Token refresh lock wait timed out");
                throw unavailable();
            }
            sleepBeforeRetry(deadline);
        }
    }

    private String refreshUnderLock(Long userId) {
        Account account = loadAccount(userId);
        KisTokenCacheReadResult cached = readCache(userId, account);
        if (cached.status() == KisTokenCacheReadResult.Status.HIT) {
            logCacheEvent("token_cache_hit", "INFO");
            return cached.accessToken();
        }
        if (cached.status() == KisTokenCacheReadResult.Status.UNAVAILABLE) {
            logCacheEvent("token_cache_unavailable", "WARN");
            throw unavailable();
        }

        if (account.getEncryptionFormatVersion() == null
                || account.getEncryptionFormatVersion() != SUPPORTED_ENCRYPTION_FORMAT_VERSION) {
            throw new IllegalStateException("unsupported credential encryption format");
        }

        byte[] key = keyRegistry.getKey(account.getEncryptionKeyId());
        byte[] encryptedAppKey = account.getEncryptedAppKey();
        byte[] encryptedSecretKey = account.getEncryptedSecretKey();
        try {
            DecryptedIbCredentials credentials = new DecryptedIbCredentials(
                    crypto.decrypt(key, encryptedAppKey, account.getUserId(), account.getIbId(),
                            account.getTradingEnvironment(), account.getAccountProductCode(),
                            account.getEncryptionKeyId(), CredentialField.APP_KEY),
                    crypto.decrypt(key, encryptedSecretKey, account.getUserId(), account.getIbId(),
                            account.getTradingEnvironment(), account.getAccountProductCode(),
                            account.getEncryptionKeyId(), CredentialField.SECRET_KEY)
            );
            IbToken token = kisResilience.execute(account.getTradingEnvironment(),
                    () -> ibsService.issueToken(account.getIbId(), credentials.appKey(), credentials.secretKey(),
                            account.getTradingEnvironment()));
            RedisTokenCacheExecutionResult saved = redisResilience.execute(
                    () -> tokenStore.save(
                            userId,
                            account.getTradingEnvironment(),
                            account.getAccountId(),
                            token
                    ));
            if (!saved.isStored()) {
                log.atWarn().addKeyValue("event", "token_refresh_failed")
                        .addKeyValue("reason", saved.reason()).log("Token refresh cache write failed");
                throw unavailable();
            }
            log.atInfo().addKeyValue("event", "token_refresh_success")
                    .log("Token refresh completed");
            return token.accessToken();
        } finally {
            Arrays.fill(key, (byte) 0);
            Arrays.fill(encryptedAppKey, (byte) 0);
            Arrays.fill(encryptedSecretKey, (byte) 0);
        }
    }

    private KisTokenCacheReadResult readCache(Long userId, Account account) {
        return tokenStore.read(userId, account.getTradingEnvironment(), account.getAccountId());
    }

    private Account loadAccount(Long userId) {
        return accountRepository.findByUserId(userId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
    }

    private void sleepBeforeRetry(long deadline) {
        long baseMillis = pollInterval.toMillis();
        long jitter = baseMillis == 0 ? 0 : ThreadLocalRandom.current().nextLong(JITTER_MILLIS + 1);
        long remainingMillis = Math.max(0L,
                Duration.ofNanos(Math.max(0L, deadline - System.nanoTime())).toMillis());
        long sleepMillis = Math.min(baseMillis + jitter, remainingMillis);
        if (sleepMillis == 0) {
            return;
        }
        try {
            Thread.sleep(sleepMillis);
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("token refresh wait interrupted", exception);
        }
    }

    private void logCacheEvent(String event, String level) {
        if ("WARN".equals(level)) {
            log.atWarn().addKeyValue("event", event).log("Token cache unavailable");
        } else if ("INFO".equals(level)) {
            log.atInfo().addKeyValue("event", event).log("Token cache hit");
        } else {
            log.atDebug().addKeyValue("event", event).log("Token cache miss");
        }
    }

    private static BusinessException unavailable() {
        return new BusinessException(ErrorCode.TOKEN_REFRESH_UNAVAILABLE);
    }

    private static void validateUserId(Long userId) {
        if (userId == null || userId <= 0) {
            throw new IllegalArgumentException("userId must be positive");
        }
    }

    private static Duration requireNonNegative(Duration duration, String name) {
        if (duration == null || duration.isNegative()) {
            throw new IllegalArgumentException(name + " must not be negative");
        }
        return duration;
    }
}
