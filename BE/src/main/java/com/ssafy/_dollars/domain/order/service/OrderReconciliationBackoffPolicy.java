package com.ssafy._dollars.domain.order.service;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.time.Duration;

/** Configurable, overflow-safe delay policy for read-only reconciliation attempts. */
@Component
public class OrderReconciliationBackoffPolicy {

    private final Duration baseDelay;
    private final Duration maxDelay;
    private final Duration rateLimitDelay;
    private final Duration notFoundDelay;

    public OrderReconciliationBackoffPolicy(
            @Value("${ib.kis.order-reconciliation.retry-base-delay:2s}") Duration baseDelay,
            @Value("${ib.kis.order-reconciliation.retry-max-delay:1m}") Duration maxDelay,
            @Value("${ib.kis.order-reconciliation.rate-limit-delay:30s}") Duration rateLimitDelay,
            @Value("${ib.kis.order-reconciliation.not-found-delay:2s}") Duration notFoundDelay
    ) {
        this.baseDelay = positive(baseDelay, "retry base delay");
        this.maxDelay = positive(maxDelay, "retry max delay");
        this.rateLimitDelay = positive(rateLimitDelay, "rate limit delay");
        this.notFoundDelay = positive(notFoundDelay, "not found delay");
        if (baseDelay.compareTo(maxDelay) > 0) {
            throw new IllegalArgumentException("retry base delay must not exceed retry max delay");
        }
    }

    public Duration retryDelay(int nextFailureCount, boolean rateLimited) {
        if (nextFailureCount < 1) {
            throw new IllegalArgumentException("failure count must be positive");
        }
        Duration delay = baseDelay;
        for (int attempt = 1; attempt < nextFailureCount && delay.compareTo(maxDelay) < 0; attempt++) {
            try {
                Duration doubled = delay.multipliedBy(2);
                delay = doubled.compareTo(maxDelay) > 0 ? maxDelay : doubled;
            } catch (ArithmeticException overflow) {
                delay = maxDelay;
            }
        }
        if (rateLimited && delay.compareTo(rateLimitDelay) < 0) {
            return rateLimitDelay;
        }
        return delay;
    }

    public Duration notFoundDelay() {
        return notFoundDelay;
    }

    private static Duration positive(Duration value, String name) {
        if (value == null || value.isZero() || value.isNegative()) {
            throw new IllegalArgumentException(name + " must be positive");
        }
        return value;
    }
}
