package com.ssafy._dollars.domain.investment_bank.client;

import java.time.LocalDateTime;


public record IbToken(
        String accessToken,
        LocalDateTime expiresAt
) {

    @Override
    public String toString() {
        return "IbToken[accessToken=<redacted>, expiresAt=" + expiresAt + ']';
    }
}
