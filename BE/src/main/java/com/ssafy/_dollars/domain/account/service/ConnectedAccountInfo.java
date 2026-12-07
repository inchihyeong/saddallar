package com.ssafy._dollars.domain.account.service;

public record ConnectedAccountInfo(
        Integer accountId,
        Integer ibId,
        String ibName,
        String ibCode,
        String tradingEnvironment,
        String maskedAccountNumber
) {
}
