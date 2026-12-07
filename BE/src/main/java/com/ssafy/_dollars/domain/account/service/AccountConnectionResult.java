package com.ssafy._dollars.domain.account.service;

public record AccountConnectionResult(
        Integer accountId,
        Integer ibId,
        String tradingEnvironment
) {
}
