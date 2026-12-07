package com.ssafy._dollars.domain.account.service;

import java.util.Objects;
import java.util.Optional;

import org.springframework.stereotype.Service;

import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationException;
import com.ssafy._dollars.domain.account.coordination.UserKisOperationCoordinator;
import com.ssafy._dollars.domain.account.resilience.KisValidationResilienceExecutor;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheExecutionResult;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;
import com.ssafy._dollars.domain.account.token.KisTokenStore;
import com.ssafy._dollars.domain.investment_bank.client.IbToken;
import com.ssafy._dollars.domain.investment_bank.dto.request.AccountRegist;
import com.ssafy._dollars.domain.investment_bank.service.IbsService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import lombok.extern.slf4j.Slf4j;

@Service
@Slf4j
public class AccountConnectionService {

    private final AccountService accountService;
    private final IbsService ibsService;
    private final KisValidationResilienceExecutor kisValidationResilienceExecutor;
    private final KisTokenStore kisTokenStore;
    private final RedisTokenCacheResilienceExecutor redisTokenCacheResilienceExecutor;
    private final MeterRegistry meterRegistry;
    private final UserKisOperationCoordinator coordinator;

    public AccountConnectionService(
            AccountService accountService,
            IbsService ibsService,
            KisValidationResilienceExecutor kisValidationResilienceExecutor,
            KisTokenStore kisTokenStore,
            RedisTokenCacheResilienceExecutor redisTokenCacheResilienceExecutor,
            MeterRegistry meterRegistry,
            UserKisOperationCoordinator coordinator
    ) {
        this.accountService = Objects.requireNonNull(accountService, "accountService must not be null");
        this.ibsService = Objects.requireNonNull(ibsService, "ibsService must not be null");
        this.kisValidationResilienceExecutor = Objects.requireNonNull(
                kisValidationResilienceExecutor,
                "kisValidationResilienceExecutor must not be null"
        );
        this.kisTokenStore = Objects.requireNonNull(kisTokenStore, "kisTokenStore must not be null");
        this.redisTokenCacheResilienceExecutor = Objects.requireNonNull(
                redisTokenCacheResilienceExecutor,
                "redisTokenCacheResilienceExecutor must not be null"
        );
        this.meterRegistry = Objects.requireNonNull(meterRegistry, "meterRegistry must not be null");
        this.coordinator = Objects.requireNonNull(coordinator, "coordinator must not be null");
    }

    public AccountConnectionResult connect(AccountConnectionCommand command) {
        Objects.requireNonNull(command, "command must not be null");

        accountService.ensureNotConnected(command.userId());

        Optional<AccountConnectionResult> result;
        try {
            result = coordinator.tryExecute(command.userId(), () -> connectUnderLock(command));
        } catch (UserKisCoordinationException exception) {
            log.atError()
                    .addKeyValue("event", "account_connection_coordination_failed")
                    .addKeyValue("reason", exception.reason())
                    .log("Account connection coordination is unavailable");
            Counter.builder("account.connection.lock")
                    .tags("result", "failure", "reason", exception.reason().name())
                    .register(meterRegistry)
                    .increment();
            throw new BusinessException(ErrorCode.SERVICE_UNAVAILABLE);
        }
        if (result.isPresent()) {
            return result.get();
        }

        if (accountService.isConnected(command.userId())) {
            throw new BusinessException(ErrorCode.ACCOUNT_ALREADY_CONNECTED);
        }
        log.atWarn()
                .addKeyValue("event", "account_connection_lock_contended")
                .addKeyValue("reason", "IN_PROGRESS")
                .log("Account connection is already in progress");
        Counter.builder("account.connection.lock")
                .tags("result", "contended", "reason", "ACCOUNT_CONNECTION_IN_PROGRESS")
                .register(meterRegistry)
                .increment();
        throw new BusinessException(ErrorCode.ACCOUNT_CONNECTION_IN_PROGRESS);
    }

    private AccountConnectionResult connectUnderLock(AccountConnectionCommand command) {
        accountService.ensureNotConnected(command.userId());

        IbToken token = kisValidationResilienceExecutor.execute(command.tradingEnvironment(), () -> ibsService.validateIbs(
                new AccountRegist(command.ibId(), command.accountNumber(), command.appKey(), command.secretKey()),
                command.accountProductCode(),
                command.tradingEnvironment()
        ));

        Account account = accountService.register(
                command.userId(),
                command.ibId(),
                command.tradingEnvironment(),
                command.accountProductCode(),
                command.appKey(),
                command.secretKey(),
                command.accountNumber()
        );

        RedisTokenCacheExecutionResult cacheResult = redisTokenCacheResilienceExecutor.execute(
                () -> kisTokenStore.save(
                        command.userId(),
                        command.tradingEnvironment(),
                        account.getAccountId(),
                        token
                )
        );
        logCacheResult(cacheResult);
        recordConnectionMetrics(command.tradingEnvironment(), cacheResult);
        logConnectionCompleted(cacheResult);

        return new AccountConnectionResult(
                account.getAccountId(),
                account.getIbId(),
                account.getTradingEnvironment()
        );
    }

    private void logCacheResult(RedisTokenCacheExecutionResult cacheResult) {
        if (cacheResult.isStored()) {
            return;
        }

        if (cacheResult == RedisTokenCacheExecutionResult.UNEXPECTED) {
            log.atError()
                    .addKeyValue("event", "kis_token_cache_failed")
                    .addKeyValue("target", "REDIS")
                    .addKeyValue("result", "degraded")
                    .addKeyValue("reason", cacheResult.reason())
                    .log("KIS token cache degraded");
            return;
        }

        log.atWarn()
                .addKeyValue("event", "kis_token_cache_failed")
                .addKeyValue("target", "REDIS")
                .addKeyValue("result", "degraded")
                .addKeyValue("reason", cacheResult.reason())
                .log("KIS token cache degraded");
    }

    private void logConnectionCompleted(RedisTokenCacheExecutionResult cacheResult) {
        String tokenCache = cacheResult.isStored() ? "stored" : "degraded";
        log.atInfo()
                .addKeyValue("event", "account_connection_completed")
                .addKeyValue("result", "success")
                .addKeyValue("tokenCache", tokenCache)
                .log("Account connection completed");
    }

    private void recordConnectionMetrics(
            String tradingEnvironment,
            RedisTokenCacheExecutionResult cacheResult
    ) {
        String tokenCache = cacheResult.isStored() ? "stored" : "degraded";
        Counter.builder("account.connection")
                .tags(
                        "result", "success",
                        "environment", tradingEnvironment,
                        "token_cache", tokenCache
                )
                .register(meterRegistry)
                .increment();

        if (!cacheResult.isStored()) {
            Counter.builder("account.connection.cache")
                    .tags(
                            "target", "REDIS",
                            "result", "degraded",
                            "reason", cacheResult.reason()
                    )
                    .register(meterRegistry)
                    .increment();
        }
    }
}
