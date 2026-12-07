package com.ssafy._dollars.domain.account.service;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;

import com.ssafy._dollars.domain.account.dto.request.AccountConnectRequest;
import com.ssafy._dollars.domain.account.parser.KisAccountNumberParser;

class AccountConnectionRequestMapperTest {

    private final AccountConnectionRequestMapper mapper =
            new AccountConnectionRequestMapper(new KisAccountNumberParser());

    @Test
    void mapsAuthenticatedUserAndCanonicalAccountNumberToCommand() {
        AccountConnectionCommand command = mapper.toCommand(
                42L,
                new AccountConnectRequest(
                        1,
                        "demo",
                        "00123456-01",
                        "APP_KEY",
                        "SECRET_KEY"
                )
        );

        assertThat(command.userId()).isEqualTo(42L);
        assertThat(command.ibId()).isEqualTo(1);
        assertThat(command.tradingEnvironment()).isEqualTo("demo");
        assertThat(command.accountProductCode()).isEqualTo("01");
        assertThat(command.accountNumber()).isEqualTo("00123456");
        assertThat(command.appKey()).isEqualTo("APP_KEY");
        assertThat(command.secretKey()).isEqualTo("SECRET_KEY");
    }
}
