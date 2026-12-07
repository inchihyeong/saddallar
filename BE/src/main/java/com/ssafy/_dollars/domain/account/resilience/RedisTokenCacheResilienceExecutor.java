package com.ssafy._dollars.domain.account.resilience;

import java.util.Objects;
import java.util.function.Supplier;

import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.stereotype.Component;

import com.ssafy._dollars.domain.account.token.KisTokenCacheWriteResult;
import com.ssafy._dollars.domain.account.token.KisTokenCacheReadResult;

import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.retry.Retry;

@Component
public class RedisTokenCacheResilienceExecutor {

    private final CircuitBreaker circuitBreaker;
    private final Retry retry;

    public RedisTokenCacheResilienceExecutor(
            @Qualifier("redisTokenCircuitBreaker") CircuitBreaker circuitBreaker,
            @Qualifier("redisTokenRetry") Retry retry
    ) {
        this.circuitBreaker = Objects.requireNonNull(circuitBreaker, "circuitBreaker must not be null");
        this.retry = Objects.requireNonNull(retry, "retry must not be null");
    }

    public RedisTokenCacheExecutionResult execute(Supplier<KisTokenCacheWriteResult> writeOperation) {
        Objects.requireNonNull(writeOperation, "writeOperation must not be null");

        Supplier<KisTokenCacheWriteResult> circuitProtected =
                CircuitBreaker.decorateSupplier(circuitBreaker, writeOperation);
        Supplier<KisTokenCacheWriteResult> retryProtected = Retry.decorateSupplier(retry, circuitProtected);

        try {
            KisTokenCacheWriteResult result = retryProtected.get();
            return result == KisTokenCacheWriteResult.STORED
                    ? RedisTokenCacheExecutionResult.STORED
                    : RedisTokenCacheExecutionResult.SKIPPED_EXPIRED;
        } catch (CallNotPermittedException exception) {
            return RedisTokenCacheExecutionResult.CIRCUIT_OPEN;
        } catch (RuntimeException exception) {
            return isRedisInfrastructureFailure(exception)
                    ? RedisTokenCacheExecutionResult.RETRY_EXHAUSTED
                    : RedisTokenCacheExecutionResult.UNEXPECTED;
        }
    }

    public KisTokenCacheReadResult executeRead(Supplier<String> readOperation) {
        Objects.requireNonNull(readOperation, "readOperation must not be null");

        Supplier<String> circuitProtected = CircuitBreaker.decorateSupplier(circuitBreaker, readOperation);
        Supplier<String> retryProtected = Retry.decorateSupplier(retry, circuitProtected);

        try {
            String token = retryProtected.get();
            return token == null || token.isBlank()
                    ? KisTokenCacheReadResult.miss()
                    : KisTokenCacheReadResult.hit(token);
        } catch (CallNotPermittedException exception) {
            return KisTokenCacheReadResult.unavailable();
        } catch (RuntimeException exception) {
            return KisTokenCacheReadResult.unavailable();
        }
    }

    public RedisTokenCacheCleanupExecutionResult executeDelete(Supplier<Boolean> deleteOperation) {
        Objects.requireNonNull(deleteOperation, "deleteOperation must not be null");

        Supplier<Boolean> circuitProtected = CircuitBreaker.decorateSupplier(circuitBreaker, deleteOperation);
        Supplier<Boolean> retryProtected = Retry.decorateSupplier(retry, circuitProtected);

        try {
            return Boolean.TRUE.equals(retryProtected.get())
                    ? RedisTokenCacheCleanupExecutionResult.DELETED
                    : RedisTokenCacheCleanupExecutionResult.ALREADY_ABSENT;
        } catch (CallNotPermittedException exception) {
            return RedisTokenCacheCleanupExecutionResult.CIRCUIT_OPEN;
        } catch (RuntimeException exception) {
            return isRedisInfrastructureFailure(exception)
                    ? RedisTokenCacheCleanupExecutionResult.RETRY_EXHAUSTED
                    : RedisTokenCacheCleanupExecutionResult.UNEXPECTED;
        }
    }

    static boolean isRedisInfrastructureFailure(Throwable exception) {
        return exception instanceof RedisConnectionFailureException
                || exception instanceof QueryTimeoutException;
    }
}
