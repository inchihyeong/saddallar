package com.ssafy._dollars.domain.order.service;

import org.junit.jupiter.api.Test;

import java.time.Duration;

import static org.assertj.core.api.Assertions.assertThat;

class OrderReconciliationBackoffPolicyTest {

    private final OrderReconciliationBackoffPolicy policy = new OrderReconciliationBackoffPolicy(
            Duration.ofSeconds(2), Duration.ofSeconds(10), Duration.ofSeconds(30), Duration.ofSeconds(2));

    @Test
    void exponentialDelayDoublesAndCapsAtMaximum() {
        assertThat(policy.retryDelay(1, false)).isEqualTo(Duration.ofSeconds(2));
        assertThat(policy.retryDelay(2, false)).isEqualTo(Duration.ofSeconds(4));
        assertThat(policy.retryDelay(3, false)).isEqualTo(Duration.ofSeconds(8));
        assertThat(policy.retryDelay(4, false)).isEqualTo(Duration.ofSeconds(10));
        assertThat(policy.retryDelay(Integer.MAX_VALUE, false)).isEqualTo(Duration.ofSeconds(10));
    }

    @Test
    void rateLimitUsesAtLeastConfiguredHardDelay() {
        assertThat(policy.retryDelay(1, true)).isEqualTo(Duration.ofSeconds(30));
        assertThat(policy.retryDelay(20, true)).isEqualTo(Duration.ofSeconds(30));
    }
}
