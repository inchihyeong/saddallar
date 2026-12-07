package com.ssafy._dollars.domain.account.dto;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;

import com.ssafy._dollars.domain.account.dto.response.AccountConnectResponse;
import com.ssafy._dollars.domain.account.service.AccountConnectionResult;

class AccountConnectResponseTest {

    @Test
    void exposesOnlySafeConnectionFields() {
        AccountConnectResponse response = AccountConnectResponse.from(
                new AccountConnectionResult(10, 1, "real")
        );

        assertThat(response.accountId()).isEqualTo(10);
        assertThat(response.ibId()).isEqualTo(1);
        assertThat(response.tradingEnvironment()).isEqualTo("real");
        assertThat(AccountConnectResponse.class.getRecordComponents())
                .extracting(component -> component.getName())
                .containsExactly("accountId", "ibId", "tradingEnvironment");
    }
}
