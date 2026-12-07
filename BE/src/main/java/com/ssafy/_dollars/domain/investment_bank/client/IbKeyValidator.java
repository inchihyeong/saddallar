package com.ssafy._dollars.domain.investment_bank.client;


import com.ssafy._dollars.domain.investment_bank.entity.IbCode;

public interface IbKeyValidator {
    IbCode supportIbId();

    IbToken issueToken(String appKey, String secretKey, String tradingEnvironment);

    /**
     * 증권사 토큰 발급과 계좌 접근 검증을 모두 수행하고, 발급된 토큰을 돌려준다.
     */
    IbToken validate(
            String appKey,
            String secretKey,
            String accountNumber,
            String accountProductCode,
            String tradingEnvironment
    );
}
