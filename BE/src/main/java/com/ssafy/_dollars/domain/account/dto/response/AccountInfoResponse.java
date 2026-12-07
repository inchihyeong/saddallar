package com.ssafy._dollars.domain.account.dto.response;

import com.ssafy._dollars.domain.account.service.ConnectedAccountInfo;

public record AccountInfoResponse(
        Integer accountId,
        Integer ibId,
        String ibName,
        String ibCode,
        String tradingEnvironment,
        String maskedAccountNumber
) {

    public static AccountInfoResponse from(ConnectedAccountInfo result) {
        return new AccountInfoResponse(
                result.accountId(),
                result.ibId(),
                result.ibName(),
                result.ibCode(),
                result.tradingEnvironment(),
                result.maskedAccountNumber()
        );
    }
}
