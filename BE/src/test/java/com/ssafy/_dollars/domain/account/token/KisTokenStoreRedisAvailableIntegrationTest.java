package com.ssafy._dollars.domain.account.token;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.data.redis.connection.RedisStandaloneConfiguration;
import org.springframework.data.redis.connection.lettuce.LettuceClientConfiguration;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.StringRedisTemplate;

import com.ssafy._dollars.domain.investment_bank.client.IbToken;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;

import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.retry.Retry;
import io.github.resilience4j.retry.RetryConfig;
import org.springframework.data.redis.RedisConnectionFailureException;

@EnabledIfEnvironmentVariable(named = "RUN_REDIS_AVAILABLE_INTEGRATION_TEST", matches = "true")
class KisTokenStoreRedisAvailableIntegrationTest {

    private static final ZoneId SEOUL = ZoneId.of("Asia/Seoul");
    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-09-11T03:00:00Z"), SEOUL);
    private static final Long USER_ID = 987654321L;
    private static final Integer ACCOUNT_ID = 100;
    private static final String KEY = "kis:token:demo:987654321:100";

    private LettuceConnectionFactory connectionFactory;
    private StringRedisTemplate redisTemplate;

    @AfterEach
    void tearDown() {
        if (redisTemplate != null) {
            redisTemplate.delete(KEY);
        }
        if (connectionFactory != null) {
            connectionFactory.destroy();
        }
    }

    @Test
    void storesTokenAndAppliesExpiryMinusSafetyMarginAgainstRealRedis() {
        redisTemplate = redisTemplate();
        KisTokenStore tokenStore = new KisTokenStore(redisTemplate, CLOCK, executor());
        IbToken token = new IbToken("integration-test-token", LocalDateTime.of(2026, 9, 11, 13, 0));

        KisTokenCacheWriteResult result = tokenStore.save(USER_ID, "demo", ACCOUNT_ID, token);

        assertThat(result).isEqualTo(KisTokenCacheWriteResult.STORED);
        assertThat(redisTemplate.opsForValue().get(KEY)).isEqualTo("integration-test-token");
        assertThat(redisTemplate.getExpire(KEY, TimeUnit.SECONDS)).isBetween(3299L, 3300L);
        assertThat(tokenStore.read(USER_ID, "demo", ACCOUNT_ID).status())
                .isEqualTo(KisTokenCacheReadResult.Status.HIT);
        redisTemplate.delete(KEY);
        assertThat(tokenStore.read(USER_ID, "demo", ACCOUNT_ID).status())
                .isEqualTo(KisTokenCacheReadResult.Status.MISS);
    }

    private StringRedisTemplate redisTemplate() {
        connectionFactory = new LettuceConnectionFactory(
                new RedisStandaloneConfiguration("127.0.0.1", 6379),
                LettuceClientConfiguration.builder().commandTimeout(java.time.Duration.ofSeconds(1)).build()
        );
        connectionFactory.afterPropertiesSet();

        StringRedisTemplate template = new StringRedisTemplate(connectionFactory);
        template.afterPropertiesSet();
        return template;
    }

    private RedisTokenCacheResilienceExecutor executor() {
        CircuitBreakerConfig circuitBreakerConfig = CircuitBreakerConfig.custom()
                .recordException(exception -> exception instanceof RedisConnectionFailureException)
                .build();
        RetryConfig retryConfig = RetryConfig.custom()
                .maxAttempts(2)
                .waitDuration(java.time.Duration.ofMillis(1))
                .retryOnException(exception -> exception instanceof RedisConnectionFailureException)
                .build();
        return new RedisTokenCacheResilienceExecutor(
                CircuitBreaker.of("redisAvailableIntegration", circuitBreakerConfig),
                Retry.of("redisAvailableIntegration", retryConfig)
        );
    }
}
