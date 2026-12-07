package com.ssafy._dollars.domain.account.service;

import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheCleanupExecutionResult;

public record AccountDisconnectResult(
        Status status,
        RedisTokenCacheCleanupExecutionResult tokenCacheCleanup
) {

    public enum Status {
        DISCONNECTED,
        ALREADY_DISCONNECTED
    }

    public static AccountDisconnectResult disconnected(
            RedisTokenCacheCleanupExecutionResult tokenCacheCleanup
    ) {
        return new AccountDisconnectResult(Status.DISCONNECTED, tokenCacheCleanup);
    }

    public static AccountDisconnectResult alreadyDisconnected() {
        return new AccountDisconnectResult(Status.ALREADY_DISCONNECTED, null);
    }

    public boolean disconnected() {
        return status == Status.DISCONNECTED;
    }
}
