package com.ssafy._dollars.domain.account.service;

public record AccountConnectionCommand(
        Long userId,
        Integer ibId,
        String tradingEnvironment,
        String accountProductCode,
        String appKey,
        String secretKey,
        String accountNumber
) {

    @Override
    public String toString() {
        return "AccountConnectionCommand["
                + "userId=" + userId
                + ", ibId=" + ibId
                + ", tradingEnvironment=" + tradingEnvironment
                + ", accountProductCode=" + accountProductCode
                + ", appKey=<redacted>"
                + ", secretKey=<redacted>"
                + ", accountNumber=<redacted>]";
    }
}
