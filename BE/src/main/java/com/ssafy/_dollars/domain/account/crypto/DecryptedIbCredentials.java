package com.ssafy._dollars.domain.account.crypto;

public record DecryptedIbCredentials(String appKey, String secretKey) {

    @Override
    public String toString() {
        return "DecryptedIbCredentials[appKey=<redacted>, secretKey=<redacted>]";
    }
}
