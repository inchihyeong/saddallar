package com.ssafy._dollars.domain.account.resilience;

public enum RedisTokenCacheCleanupExecutionResult {
    DELETED("NONE"),
    ALREADY_ABSENT("NONE"),
    CIRCUIT_OPEN("REDIS_CIRCUIT_OPEN"),
    RETRY_EXHAUSTED("REDIS_RETRY_EXHAUSTED"),
    UNEXPECTED("REDIS_UNEXPECTED");

    private final String reason;

    RedisTokenCacheCleanupExecutionResult(String reason) {
        this.reason = reason;
    }

    public String reason() {
        return reason;
    }

    public boolean isSuccessful() {
        return this == DELETED || this == ALREADY_ABSENT;
    }
}
