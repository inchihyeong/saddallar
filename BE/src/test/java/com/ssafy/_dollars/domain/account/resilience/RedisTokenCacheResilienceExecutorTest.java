package com.ssafy._dollars.domain.account.resilience;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;
import java.util.concurrent.atomic.AtomicInteger;

import org.junit.jupiter.api.Test;
import org.springframework.data.redis.RedisConnectionFailureException;

import com.ssafy._dollars.domain.account.token.KisTokenCacheWriteResult;
import com.ssafy._dollars.domain.account.token.KisTokenCacheReadResult;

import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.retry.Retry;
import io.github.resilience4j.retry.RetryConfig;

class RedisTokenCacheResilienceExecutorTest {

    @Test
    void retriesOneTimeAfterRedisInfrastructureFailureAndThenSucceeds() {
        RedisTokenCacheResilienceExecutor executor = newExecutor();
        AtomicInteger attempts = new AtomicInteger();

        RedisTokenCacheExecutionResult result = executor.execute(() -> {
            if (attempts.incrementAndGet() == 1) {
                throw new RedisConnectionFailureException("connection failure");
            }
            return KisTokenCacheWriteResult.STORED;
        });

        assertThat(result).isEqualTo(RedisTokenCacheExecutionResult.STORED);
        assertThat(attempts).hasValue(2);
    }

    @Test
    void returnsDegradedResultWhenBothRedisAttemptsFail() {
        RedisTokenCacheResilienceExecutor executor = newExecutor();
        AtomicInteger attempts = new AtomicInteger();

        RedisTokenCacheExecutionResult result = executor.execute(() -> {
            attempts.incrementAndGet();
            throw new RedisConnectionFailureException("connection failure");
        });

        assertThat(result).isEqualTo(RedisTokenCacheExecutionResult.RETRY_EXHAUSTED);
        assertThat(attempts).hasValue(2);
    }

    @Test
    void skipsRedisAttemptWhenCircuitIsOpen() {
        CircuitBreaker circuitBreaker = circuitBreaker();
        circuitBreaker.transitionToOpenState();
        RedisTokenCacheResilienceExecutor executor = new RedisTokenCacheResilienceExecutor(circuitBreaker, retry());
        AtomicInteger attempts = new AtomicInteger();

        RedisTokenCacheExecutionResult result = executor.execute(() -> {
            attempts.incrementAndGet();
            return KisTokenCacheWriteResult.STORED;
        });

        assertThat(result).isEqualTo(RedisTokenCacheExecutionResult.CIRCUIT_OPEN);
        assertThat(attempts).hasValue(0);
    }

    @Test
    void doesNotRetryProgrammingErrors() {
        RedisTokenCacheResilienceExecutor executor = newExecutor();
        AtomicInteger attempts = new AtomicInteger();

        RedisTokenCacheExecutionResult result = executor.execute(() -> {
            attempts.incrementAndGet();
            throw new IllegalArgumentException("invalid cache input");
        });

        assertThat(result).isEqualTo(RedisTokenCacheExecutionResult.UNEXPECTED);
        assertThat(attempts).hasValue(1);
    }

    @Test
    void distinguishesReadHitAndMiss() {
        RedisTokenCacheResilienceExecutor executor = newExecutor();

        assertThat(executor.executeRead(() -> "token").status())
                .isEqualTo(KisTokenCacheReadResult.Status.HIT);
        assertThat(executor.executeRead(() -> null).status())
                .isEqualTo(KisTokenCacheReadResult.Status.MISS);
    }

    @Test
    void mapsReadInfrastructureFailureToUnavailableNotMiss() {
        RedisTokenCacheResilienceExecutor executor = newExecutor();

        KisTokenCacheReadResult result = executor.executeRead(() -> {
            throw new RedisConnectionFailureException("connection failure");
        });

        assertThat(result.status()).isEqualTo(KisTokenCacheReadResult.Status.UNAVAILABLE);
    }

    @Test
    void retriesRedisDeleteAndReportsDeleted() {
        RedisTokenCacheResilienceExecutor executor = newExecutor();
        AtomicInteger attempts = new AtomicInteger();

        RedisTokenCacheCleanupExecutionResult result = executor.executeDelete(() -> {
            if (attempts.incrementAndGet() == 1) {
                throw new RedisConnectionFailureException("connection failure");
            }
            return true;
        });

        assertThat(result).isEqualTo(RedisTokenCacheCleanupExecutionResult.DELETED);
        assertThat(attempts).hasValue(2);
    }

    @Test
    void reportsAlreadyAbsentWithoutTreatingItAsFailure() {
        RedisTokenCacheResilienceExecutor executor = newExecutor();

        assertThat(executor.executeDelete(() -> false))
                .isEqualTo(RedisTokenCacheCleanupExecutionResult.ALREADY_ABSENT);
    }

    @Test
    void reportsDeleteRetryExhaustionAsDegraded() {
        RedisTokenCacheResilienceExecutor executor = newExecutor();
        AtomicInteger attempts = new AtomicInteger();

        RedisTokenCacheCleanupExecutionResult result = executor.executeDelete(() -> {
            attempts.incrementAndGet();
            throw new RedisConnectionFailureException("connection failure");
        });

        assertThat(result).isEqualTo(RedisTokenCacheCleanupExecutionResult.RETRY_EXHAUSTED);
        assertThat(attempts).hasValue(2);
    }

    private RedisTokenCacheResilienceExecutor newExecutor() {
        return new RedisTokenCacheResilienceExecutor(circuitBreaker(), retry());
    }

    private CircuitBreaker circuitBreaker() {
        CircuitBreakerConfig config = CircuitBreakerConfig.custom()
                .slidingWindowSize(10)
                .minimumNumberOfCalls(10)
                .recordException(RedisTokenCacheResilienceExecutor::isRedisInfrastructureFailure)
                .build();
        return CircuitBreaker.of("testRedis", config);
    }

    private Retry retry() {
        RetryConfig config = RetryConfig.custom()
                .maxAttempts(2)
                .waitDuration(Duration.ofMillis(1))
                .retryOnException(RedisTokenCacheResilienceExecutor::isRedisInfrastructureFailure)
                .build();
        return Retry.of("testRedis", config);
    }
}
