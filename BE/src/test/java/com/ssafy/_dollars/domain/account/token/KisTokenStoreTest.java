package com.ssafy._dollars.domain.account.token;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.mock;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneId;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;

import com.ssafy._dollars.domain.investment_bank.client.IbToken;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheResilienceExecutor;

@ExtendWith(MockitoExtension.class)
class KisTokenStoreTest {

    private static final Long USER_ID = 2001L;
    private static final Integer ACCOUNT_ID = 100;
    private static final String ACCESS_TOKEN = "test-access-token";
    private static final ZoneId SEOUL = ZoneId.of("Asia/Seoul");
    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-09-11T03:00:00Z"), SEOUL);

    @Mock
    StringRedisTemplate redisTemplate;

    @Mock
    ValueOperations<String, String> valueOperations;

    @Test
    void storesAccessTokenOnlyWithExpiryMinusFiveMinutes() {
        given(redisTemplate.opsForValue()).willReturn(valueOperations);
        KisTokenStore tokenStore = new KisTokenStore(redisTemplate, CLOCK);
        IbToken token = new IbToken(ACCESS_TOKEN, LocalDateTime.of(2026, 9, 11, 13, 0));

        KisTokenCacheWriteResult result = tokenStore.save(USER_ID, "demo", ACCOUNT_ID, token);

        assertThat(result).isEqualTo(KisTokenCacheWriteResult.STORED);
        verify(valueOperations).set(
                "kis:token:demo:2001:100",
                ACCESS_TOKEN,
                Duration.ofMinutes(55)
        );
    }

    @Test
    void skipsStorageWhenExpirySafetyMarginHasAlreadyElapsed() {
        KisTokenStore tokenStore = new KisTokenStore(redisTemplate, CLOCK);
        IbToken token = new IbToken(ACCESS_TOKEN, LocalDateTime.of(2026, 9, 11, 12, 5));

        KisTokenCacheWriteResult result = tokenStore.save(USER_ID, "real", ACCOUNT_ID, token);

        assertThat(result).isEqualTo(KisTokenCacheWriteResult.SKIPPED_EXPIRED);
        verifyNoInteractions(redisTemplate);
    }

    @Test
    void usesTheFixedRedisKeyContractAndRejectsInvalidEnvironment() {
        assertThat(KisTokenStore.tokenKey(USER_ID, "real", ACCOUNT_ID))
                .isEqualTo("kis:token:real:2001:100");
        assertThat(KisTokenStore.tokenKey(USER_ID, "demo", ACCOUNT_ID))
                .isEqualTo("kis:token:demo:2001:100");
        assertThatThrownBy(() -> KisTokenStore.tokenKey(USER_ID, "prod", ACCOUNT_ID))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> KisTokenStore.tokenKey(USER_ID, "real", 0))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void exposesExplicitReadStatuses() {
        RedisTokenCacheResilienceExecutor resilience = mock(RedisTokenCacheResilienceExecutor.class);
        given(resilience.executeRead(org.mockito.ArgumentMatchers.any())).willReturn(
                KisTokenCacheReadResult.hit(ACCESS_TOKEN));
        KisTokenStore tokenStore = new KisTokenStore(redisTemplate, CLOCK, resilience);

        KisTokenCacheReadResult result = tokenStore.read(USER_ID, "demo", ACCOUNT_ID);

        assertThat(result.status()).isEqualTo(KisTokenCacheReadResult.Status.HIT);
        assertThat(result.toString()).doesNotContain(ACCESS_TOKEN);
        verify(resilience).executeRead(org.mockito.ArgumentMatchers.any());
    }

    @Test
    void accountGenerationUserAndEnvironmentAreIsolated() {
        given(redisTemplate.opsForValue()).willReturn(valueOperations);
        given(valueOperations.get("kis:token:real:2001:100")).willReturn("token-a");

        KisTokenStore tokenStore = new KisTokenStore(redisTemplate, CLOCK);

        assertThat(tokenStore.read(USER_ID, "real", 100).status())
                .isEqualTo(KisTokenCacheReadResult.Status.HIT);
        assertThat(tokenStore.read(USER_ID, "real", 101).status())
                .isEqualTo(KisTokenCacheReadResult.Status.MISS);
        verify(valueOperations).get("kis:token:real:2001:101");
        assertThat(tokenStore.read(USER_ID, "demo", ACCOUNT_ID).status())
                .isEqualTo(KisTokenCacheReadResult.Status.MISS);
        assertThat(tokenStore.read(2002L, "real", ACCOUNT_ID).status())
                .isEqualTo(KisTokenCacheReadResult.Status.MISS);
        verify(valueOperations).get("kis:token:demo:2001:100");
        verify(valueOperations).get("kis:token:real:2002:100");
    }

    @Test
    void newLookupDoesNotFallbackToLegacyUserOnlyOrV2Key() {
        given(redisTemplate.opsForValue()).willReturn(valueOperations);
        given(valueOperations.get("kis:token:real:2001:100")).willReturn(null);

        KisTokenStore tokenStore = new KisTokenStore(redisTemplate, CLOCK);

        assertThat(tokenStore.read(USER_ID, "real", ACCOUNT_ID).status())
                .isEqualTo(KisTokenCacheReadResult.Status.MISS);
        verify(valueOperations).get("kis:token:real:2001:100");
        verify(valueOperations, org.mockito.Mockito.never()).get("kis:token:real:2001");
        verify(valueOperations, org.mockito.Mockito.never()).get("kis:token:v2:real:2001:100");
    }

    @Test
    void deletesOnlyTheAccountScopedTokenKey() {
        given(redisTemplate.delete("kis:token:real:2001:100")).willReturn(true);

        KisTokenStore tokenStore = new KisTokenStore(redisTemplate, CLOCK);

        assertThat(tokenStore.delete(USER_ID, "real", ACCOUNT_ID)).isTrue();
        verify(redisTemplate).delete("kis:token:real:2001:100");
    }

    @Test
    void treatsMissingAccountScopedTokenAsAlreadyAbsent() {
        given(redisTemplate.delete("kis:token:real:2001:100")).willReturn(false);

        KisTokenStore tokenStore = new KisTokenStore(redisTemplate, CLOCK);

        assertThat(tokenStore.delete(USER_ID, "real", ACCOUNT_ID)).isFalse();
        verify(redisTemplate).delete("kis:token:real:2001:100");
    }
}
