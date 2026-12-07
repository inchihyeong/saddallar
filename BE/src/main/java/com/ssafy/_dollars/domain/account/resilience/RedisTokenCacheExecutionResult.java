package com.ssafy._dollars.domain.account.resilience;

public enum RedisTokenCacheExecutionResult {
    STORED("NONE"),
    SKIPPED_EXPIRED("REDIS_INVALID_EXPIRY"),
    CIRCUIT_OPEN("REDIS_CIRCUIT_OPEN"),
    RETRY_EXHAUSTED("REDIS_RETRY_EXHAUSTED"),
    UNEXPECTED("REDIS_UNEXPECTED");

    private final String reason;

    RedisTokenCacheExecutionResult(String reason) {
        this.reason = reason;
    }

    public String reason() {
        return reason;
    }

    public boolean isStored() {
        return this == STORED;
    }
}
