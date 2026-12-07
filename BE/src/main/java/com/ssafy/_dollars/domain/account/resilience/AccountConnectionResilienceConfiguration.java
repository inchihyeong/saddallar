package com.ssafy._dollars.domain.account.resilience;

import java.time.Duration;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.data.redis.RedisConnectionFailureException;

import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.retry.Retry;
import io.github.resilience4j.retry.RetryConfig;

@Configuration
public class AccountConnectionResilienceConfiguration {

    @Bean("kisRealValidationBulkhead")
    Bulkhead kisRealValidationBulkhead(
            @Value("${account.connection.resilience.kis.real.bulkhead.max-concurrent-calls:10}") int maxConcurrentCalls,
            @Value("${account.connection.resilience.kis.real.bulkhead.max-wait-duration:0s}") Duration maxWaitDuration
    ) {
        return bulkhead("kisRealValidation", maxConcurrentCalls, maxWaitDuration);
    }

    @Bean("kisDemoValidationBulkhead")
    Bulkhead kisDemoValidationBulkhead(
            @Value("${account.connection.resilience.kis.demo.bulkhead.max-concurrent-calls:10}") int maxConcurrentCalls,
            @Value("${account.connection.resilience.kis.demo.bulkhead.max-wait-duration:0s}") Duration maxWaitDuration
    ) {
        return bulkhead("kisDemoValidation", maxConcurrentCalls, maxWaitDuration);
    }

    @Bean("kisRealValidationCircuitBreaker")
    CircuitBreaker kisRealValidationCircuitBreaker(
            @Value("${account.connection.resilience.kis.real.circuit-breaker.sliding-window-size:10}") int slidingWindowSize,
            @Value("${account.connection.resilience.kis.real.circuit-breaker.minimum-number-of-calls:5}") int minimumNumberOfCalls,
            @Value("${account.connection.resilience.kis.real.circuit-breaker.failure-rate-threshold:50}") float failureRateThreshold,
            @Value("${account.connection.resilience.kis.real.circuit-breaker.wait-duration-in-open-state:30s}") Duration waitDurationInOpenState
    ) {
        return circuitBreaker(
                "kisRealValidation",
                slidingWindowSize,
                minimumNumberOfCalls,
                failureRateThreshold,
                waitDurationInOpenState,
                AccountConnectionResilienceConfiguration::isKisDownstreamFailure
        );
    }

    @Bean("kisDemoValidationCircuitBreaker")
    CircuitBreaker kisDemoValidationCircuitBreaker(
            @Value("${account.connection.resilience.kis.demo.circuit-breaker.sliding-window-size:10}") int slidingWindowSize,
            @Value("${account.connection.resilience.kis.demo.circuit-breaker.minimum-number-of-calls:5}") int minimumNumberOfCalls,
            @Value("${account.connection.resilience.kis.demo.circuit-breaker.failure-rate-threshold:50}") float failureRateThreshold,
            @Value("${account.connection.resilience.kis.demo.circuit-breaker.wait-duration-in-open-state:30s}") Duration waitDurationInOpenState
    ) {
        return circuitBreaker(
                "kisDemoValidation",
                slidingWindowSize,
                minimumNumberOfCalls,
                failureRateThreshold,
                waitDurationInOpenState,
                AccountConnectionResilienceConfiguration::isKisDownstreamFailure
        );
    }

    @Bean("redisTokenCircuitBreaker")
    CircuitBreaker redisTokenCircuitBreaker(
            @Value("${account.connection.resilience.redis.circuit-breaker.sliding-window-size:10}") int slidingWindowSize,
            @Value("${account.connection.resilience.redis.circuit-breaker.minimum-number-of-calls:5}") int minimumNumberOfCalls,
            @Value("${account.connection.resilience.redis.circuit-breaker.failure-rate-threshold:50}") float failureRateThreshold,
            @Value("${account.connection.resilience.redis.circuit-breaker.wait-duration-in-open-state:30s}") Duration waitDurationInOpenState
    ) {
        return circuitBreaker(
                "redisTokenCache",
                slidingWindowSize,
                minimumNumberOfCalls,
                failureRateThreshold,
                waitDurationInOpenState,
                AccountConnectionResilienceConfiguration::isRedisInfrastructureFailure
        );
    }

    @Bean("redisTokenRetry")
    Retry redisTokenRetry(
            @Value("${account.connection.resilience.redis.retry.max-attempts:2}") int maxAttempts,
            @Value("${account.connection.resilience.redis.retry.wait-duration:50ms}") Duration waitDuration
    ) {
        RetryConfig config = RetryConfig.custom()
                .maxAttempts(maxAttempts)
                .waitDuration(waitDuration)
                .retryOnException(AccountConnectionResilienceConfiguration::isRedisInfrastructureFailure)
                .build();
        return Retry.of("redisTokenCache", config);
    }

    private static boolean isKisDownstreamFailure(Throwable exception) {
        return exception instanceof BusinessException businessException
                && businessException.getErrorCode() == ErrorCode.IB_UNAVAILABLE;
    }

    private static boolean isRedisInfrastructureFailure(Throwable exception) {
        return exception instanceof RedisConnectionFailureException
                || exception instanceof QueryTimeoutException;
    }

    private static Bulkhead bulkhead(String name, int maxConcurrentCalls, Duration maxWaitDuration) {
        BulkheadConfig config = BulkheadConfig.custom()
                .maxConcurrentCalls(maxConcurrentCalls)
                .maxWaitDuration(maxWaitDuration)
                .build();
        return Bulkhead.of(name, config);
    }

    private static CircuitBreaker circuitBreaker(
            String name,
            int slidingWindowSize,
            int minimumNumberOfCalls,
            float failureRateThreshold,
            Duration waitDurationInOpenState,
            java.util.function.Predicate<Throwable> recordExceptionPredicate
    ) {
        CircuitBreakerConfig config = CircuitBreakerConfig.custom()
                .slidingWindowSize(slidingWindowSize)
                .minimumNumberOfCalls(minimumNumberOfCalls)
                .failureRateThreshold(failureRateThreshold)
                .waitDurationInOpenState(waitDurationInOpenState)
                .recordException(recordExceptionPredicate)
                .build();
        return CircuitBreaker.of(name, config);
    }
}
