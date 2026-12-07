package com.ssafy._dollars.domain.account.service;

import java.util.Objects;
import java.util.Optional;

import org.springframework.stereotype.Service;

import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationException;
import com.ssafy._dollars.domain.account.coordination.UserKisOperationCoordinator;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheCleanupExecutionResult;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;
import com.ssafy._dollars.domain.account.token.KisTokenStore;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import lombok.extern.slf4j.Slf4j;

@Service
@Slf4j
public class AccountDisconnectService {

    private final AccountService accountService;
    private final KisTokenStore kisTokenStore;
    private final RedisTokenCacheResilienceExecutor redisTokenCacheResilienceExecutor;
    private final UserKisOperationCoordinator coordinator;
    private final MeterRegistry meterRegistry;

    public AccountDisconnectService(
            AccountService accountService,
            KisTokenStore kisTokenStore,
            RedisTokenCacheResilienceExecutor redisTokenCacheResilienceExecutor,
            UserKisOperationCoordinator coordinator,
            MeterRegistry meterRegistry
    ) {
        this.accountService = Objects.requireNonNull(accountService, "accountService must not be null");
        this.kisTokenStore = Objects.requireNonNull(kisTokenStore, "kisTokenStore must not be null");
        this.redisTokenCacheResilienceExecutor = Objects.requireNonNull(
                redisTokenCacheResilienceExecutor,
                "redisTokenCacheResilienceExecutor must not be null"
        );
        this.coordinator = Objects.requireNonNull(coordinator, "coordinator must not be null");
        this.meterRegistry = Objects.requireNonNull(meterRegistry, "meterRegistry must not be null");
    }

    public AccountDisconnectResult disconnect(Long userId) {
        validateUserId(userId);

        Optional<AccountDisconnectCommitResult> coordinated;
        try {
            coordinated = coordinator.execute(userId, () -> disconnectUnderLock(userId));
        } catch (UserKisCoordinationException exception) {
            log.atError()
                    .addKeyValue("event", "account_disconnect_coordination_failed")
                    .addKeyValue("reason", exception.reason())
                    .log("Account disconnect coordination is unavailable");
            Counter.builder("account.disconnect")
                    .tags("result", "failure", "reason", exception.reason().name())
                    .register(meterRegistry)
                    .increment();
            throw new BusinessException(ErrorCode.SERVICE_UNAVAILABLE);
        }

        if (coordinated.isEmpty()) {
            log.atWarn()
                    .addKeyValue("event", "account_disconnect_lock_contended")
                    .addKeyValue("reason", "ACCOUNT_OPERATION_IN_PROGRESS")
                    .log("Account operation is already in progress");
            Counter.builder("account.disconnect")
                    .tags("result", "contended", "reason", "ACCOUNT_OPERATION_IN_PROGRESS")
                    .register(meterRegistry)
                    .increment();
            throw new BusinessException(ErrorCode.ACCOUNT_OPERATION_IN_PROGRESS);
        }

        AccountDisconnectCommitResult commitResult = coordinated.get();
        if (!commitResult.disconnected()) {
            recordCompletion("absent", null);
            return AccountDisconnectResult.alreadyDisconnected();
        }

        RedisTokenCacheCleanupExecutionResult cleanupResult = redisTokenCacheResilienceExecutor.executeDelete(
                () -> kisTokenStore.delete(
                        userId,
                        commitResult.target().tradingEnvironment(),
                        commitResult.target().accountId()
                )
        );
        logCleanupResult(cleanupResult);
        recordCompletion(tokenCacheStatus(cleanupResult), cleanupResult);
        return AccountDisconnectResult.disconnected(cleanupResult);
    }

    private AccountDisconnectCommitResult disconnectUnderLock(Long userId) {
        Optional<AccountDisconnectTarget> target = accountService.disconnect(userId);
        return target
                .map(AccountDisconnectCommitResult::disconnected)
                .orElseGet(AccountDisconnectCommitResult::alreadyDisconnected);
    }

    private void logCleanupResult(RedisTokenCacheCleanupExecutionResult result) {
        if (result.isSuccessful()) {
            return;
        }
        log.atWarn()
                .addKeyValue("event", "account_disconnect_token_cleanup_failed")
                .addKeyValue("target", "REDIS")
                .addKeyValue("result", "degraded")
                .addKeyValue("reason", result.reason())
                .log("Account disconnect token cache cleanup degraded");
    }

    private void recordCompletion(
            String tokenCache,
            RedisTokenCacheCleanupExecutionResult cleanupResult
    ) {
        log.atInfo()
                .addKeyValue("event", "account_disconnect_completed")
                .addKeyValue("result", "success")
                .addKeyValue("tokenCache", tokenCache)
                .log("Account disconnect completed");
        Counter.builder("account.disconnect")
                .tags("result", "success", "token_cache", tokenCache)
                .register(meterRegistry)
                .increment();
        if (cleanupResult != null && !cleanupResult.isSuccessful()) {
            Counter.builder("account.disconnect.cache")
                    .tags("target", "REDIS", "result", "degraded", "reason", cleanupResult.reason())
                    .register(meterRegistry)
                    .increment();
        }
    }

    private static String tokenCacheStatus(RedisTokenCacheCleanupExecutionResult result) {
        return switch (result) {
            case DELETED -> "deleted";
            case ALREADY_ABSENT -> "absent";
            case CIRCUIT_OPEN, RETRY_EXHAUSTED, UNEXPECTED -> "degraded";
        };
    }

    private static void validateUserId(Long userId) {
        if (userId == null || userId <= 0) {
            throw new IllegalArgumentException("userId must be positive");
        }
    }

    private record AccountDisconnectCommitResult(
            Status status,
            AccountDisconnectTarget target
    ) {
        private enum Status {
            DISCONNECTED,
            ALREADY_DISCONNECTED
        }

        private static AccountDisconnectCommitResult disconnected(AccountDisconnectTarget target) {
            return new AccountDisconnectCommitResult(Status.DISCONNECTED, target);
        }

        private static AccountDisconnectCommitResult alreadyDisconnected() {
            return new AccountDisconnectCommitResult(Status.ALREADY_DISCONNECTED, null);
        }

        private boolean disconnected() {
            return status == Status.DISCONNECTED;
        }
    }
}
