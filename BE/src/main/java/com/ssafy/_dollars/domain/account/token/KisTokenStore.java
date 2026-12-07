package com.ssafy._dollars.domain.account.token;

import java.time.Clock;
import java.time.Duration;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.Objects;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Component;

import com.ssafy._dollars.domain.investment_bank.client.IbToken;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;

@Component
public class KisTokenStore {

    private static final ZoneId KIS_TIME_ZONE = ZoneId.of("Asia/Seoul");
    private static final Duration EXPIRY_SAFETY_MARGIN = Duration.ofMinutes(5);

    private final StringRedisTemplate redisTemplate;
    private final Clock clock;
    private final RedisTokenCacheResilienceExecutor resilienceExecutor;

    /**
     * Compatibility constructor for non-Spring callers that only need direct storage access.
     */
    public KisTokenStore(StringRedisTemplate redisTemplate) {
        this(redisTemplate, Clock.system(KIS_TIME_ZONE), null);
    }

    @Autowired
    public KisTokenStore(
            StringRedisTemplate redisTemplate,
            RedisTokenCacheResilienceExecutor resilienceExecutor
    ) {
        this(redisTemplate, Clock.system(KIS_TIME_ZONE), resilienceExecutor);
    }

    KisTokenStore(StringRedisTemplate redisTemplate, Clock clock) {
        this(redisTemplate, clock, null);
    }

    KisTokenStore(
            StringRedisTemplate redisTemplate,
            Clock clock,
            RedisTokenCacheResilienceExecutor resilienceExecutor
    ) {
        this.redisTemplate = Objects.requireNonNull(redisTemplate, "redisTemplate must not be null");
        this.clock = Objects.requireNonNull(clock, "clock must not be null");
        this.resilienceExecutor = resilienceExecutor;
    }

    public KisTokenCacheWriteResult save(
            Long userId,
            String tradingEnvironment,
            Integer accountId,
            IbToken token
    ) {
        String key = tokenKey(userId, tradingEnvironment, accountId);
        validateToken(token);

        Duration ttl = ttlUntil(token.expiresAt());
        if (ttl.isZero() || ttl.isNegative()) {
            return KisTokenCacheWriteResult.SKIPPED_EXPIRED;
        }

        redisTemplate.opsForValue().set(key, token.accessToken(), ttl);
        return KisTokenCacheWriteResult.STORED;
    }

    public KisTokenCacheReadResult read(Long userId, String tradingEnvironment, Integer accountId) {
        String key = tokenKey(userId, tradingEnvironment, accountId);
        if (resilienceExecutor == null) {
            return classify(redisTemplate.opsForValue().get(key));
        }
        return resilienceExecutor.executeRead(() -> redisTemplate.opsForValue().get(key));
    }

    public boolean delete(Long userId, String tradingEnvironment, Integer accountId) {
        String key = tokenKey(userId, tradingEnvironment, accountId);
        return Boolean.TRUE.equals(redisTemplate.delete(key));
    }

    private static KisTokenCacheReadResult classify(String accessToken) {
        return accessToken == null || accessToken.isBlank()
                ? KisTokenCacheReadResult.miss()
                : KisTokenCacheReadResult.hit(accessToken);
    }

    static String tokenKey(Long userId, String tradingEnvironment, Integer accountId) {
        if (userId == null || userId <= 0) {
            throw new IllegalArgumentException("userId must be positive");
        }
        if (accountId == null || accountId <= 0) {
            throw new IllegalArgumentException("accountId must be positive");
        }
        if (!"real".equals(tradingEnvironment) && !"demo".equals(tradingEnvironment)) {
            throw new IllegalArgumentException("trading environment must be real or demo");
        }
        return "kis:token:" + tradingEnvironment + ':' + userId + ':' + accountId;
    }

    private void validateToken(IbToken token) {
        if (token == null || token.accessToken() == null || token.accessToken().isBlank()
                || token.expiresAt() == null) {
            throw new IllegalArgumentException("KIS token is incomplete");
        }
    }

    private Duration ttlUntil(LocalDateTime expiresAt) {
        return Duration.between(LocalDateTime.now(clock), expiresAt).minus(EXPIRY_SAFETY_MARGIN);
    }
}
