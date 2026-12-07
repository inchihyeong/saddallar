package com.ssafy._dollars.domain.account.dto.response;

import com.ssafy._dollars.domain.account.service.AccountConnectionResult;

public record AccountConnectResponse(
        Integer accountId,
        Integer ibId,
        String tradingEnvironment
) {

    public static AccountConnectResponse from(AccountConnectionResult result) {
        return new AccountConnectResponse(
                result.accountId(),
                result.ibId(),
                result.tradingEnvironment()
        );
    }
}
