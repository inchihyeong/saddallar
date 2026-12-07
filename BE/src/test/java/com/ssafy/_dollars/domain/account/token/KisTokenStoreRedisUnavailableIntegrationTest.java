package com.ssafy._dollars.domain.account.token;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.catchThrowable;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.concurrent.atomic.AtomicInteger;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.data.redis.connection.RedisStandaloneConfiguration;
import org.springframework.data.redis.connection.lettuce.LettuceClientConfiguration;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.StringRedisTemplate;

import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheExecutionResult;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;
import com.ssafy._dollars.domain.investment_bank.client.IbToken;

import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.retry.Retry;
import io.github.resilience4j.retry.RetryConfig;

@EnabledIfEnvironmentVariable(named = "RUN_REDIS_UNAVAILABLE_INTEGRATION_TEST", matches = "true")
class KisTokenStoreRedisUnavailableIntegrationTest {

    private static final ZoneId SEOUL = ZoneId.of("Asia/Seoul");
    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-09-11T03:00:00Z"), SEOUL);
    private static final Long USER_ID = 987654321L;
    private static final Integer ACCOUNT_ID = 100;

    private LettuceConnectionFactory connectionFactory;

    @AfterEach
    void tearDown() {
        if (connectionFactory != null) {
            connectionFactory.destroy();
        }
    }

    @Test
    void translatesActualRedisConnectionFailureAndRetriesExactlyOnce() {
        RedisTokenCacheResilienceExecutor executor = executor();
        KisTokenStore tokenStore = new KisTokenStore(redisTemplate(), CLOCK, executor);
        IbToken token = new IbToken("integration-test-token", LocalDateTime.of(2026, 9, 11, 13, 0));

        assertThat(tokenStore.read(USER_ID, "demo", ACCOUNT_ID).status())
                .isEqualTo(KisTokenCacheReadResult.Status.UNAVAILABLE);

        Throwable rawFailure = catchThrowable(() -> tokenStore.save(USER_ID, "demo", ACCOUNT_ID, token));
        assertThat(rawFailure).isInstanceOf(RedisConnectionFailureException.class);

        AtomicInteger attempts = new AtomicInteger();
        RedisTokenCacheExecutionResult result = executor().execute(() -> {
            attempts.incrementAndGet();
            return tokenStore.save(USER_ID, "demo", ACCOUNT_ID, token);
        });

        assertThat(result).isEqualTo(RedisTokenCacheExecutionResult.RETRY_EXHAUSTED);
        assertThat(attempts).hasValue(2);
    }

    private StringRedisTemplate redisTemplate() {
        connectionFactory = new LettuceConnectionFactory(
                new RedisStandaloneConfiguration("127.0.0.1", 6379),
                LettuceClientConfiguration.builder().commandTimeout(Duration.ofSeconds(1)).build()
        );
        connectionFactory.afterPropertiesSet();

        StringRedisTemplate template = new StringRedisTemplate(connectionFactory);
        template.afterPropertiesSet();
        return template;
    }

    private RedisTokenCacheResilienceExecutor executor() {
        CircuitBreakerConfig circuitBreakerConfig = CircuitBreakerConfig.custom()
                .slidingWindowSize(10)
                .minimumNumberOfCalls(10)
                .recordException(exception -> exception instanceof RedisConnectionFailureException)
                .build();
        RetryConfig retryConfig = RetryConfig.custom()
                .maxAttempts(2)
                .waitDuration(Duration.ofMillis(1))
                .retryOnException(exception -> exception instanceof RedisConnectionFailureException)
                .build();
        return new RedisTokenCacheResilienceExecutor(
                CircuitBreaker.of("redisUnavailableIntegration", circuitBreakerConfig),
                Retry.of("redisUnavailableIntegration", retryConfig)
        );
    }
}
