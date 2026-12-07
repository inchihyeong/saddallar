package com.ssafy._dollars.domain.account.service;

import java.util.Objects;

import org.springframework.stereotype.Component;

import com.ssafy._dollars.domain.account.dto.request.AccountConnectRequest;
import com.ssafy._dollars.domain.account.parser.KisAccountNumber;
import com.ssafy._dollars.domain.account.parser.KisAccountNumberParser;

@Component
public class AccountConnectionRequestMapper {

    private final KisAccountNumberParser accountNumberParser;

    public AccountConnectionRequestMapper(KisAccountNumberParser accountNumberParser) {
        this.accountNumberParser = Objects.requireNonNull(accountNumberParser);
    }

    public AccountConnectionCommand toCommand(Long userId, AccountConnectRequest request) {
        Objects.requireNonNull(userId, "userId must not be null");
        Objects.requireNonNull(request, "request must not be null");

        KisAccountNumber accountNumber = accountNumberParser.parse(request.accountNumber());
        return new AccountConnectionCommand(
                userId,
                request.ibId(),
                request.tradingEnvironment(),
                accountNumber.accountProductCode(),
                request.appKey(),
                request.secretKey(),
                accountNumber.cano()
        );
    }
}
