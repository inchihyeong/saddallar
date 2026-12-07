package com.ssafy._dollars.domain.account.service;

/**
 * Snapshot required for post-commit token-cache cleanup.
 * Credentials and encrypted account fields are intentionally excluded.
 */
public record AccountDisconnectTarget(
        Integer accountId,
        String tradingEnvironment
) {
}
