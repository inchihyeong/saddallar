package com.ssafy._dollars.domain.account.parser;

import java.util.regex.Pattern;

public record KisAccountNumber(
        String cano,
        String accountProductCode
) {

    private static final Pattern CANO_PATTERN = Pattern.compile("\\d{8}");
    private static final Pattern PRODUCT_CODE_PATTERN = Pattern.compile("\\d{2}");

    public KisAccountNumber {
        if (cano == null || !CANO_PATTERN.matcher(cano).matches()
                || accountProductCode == null
                || !PRODUCT_CODE_PATTERN.matcher(accountProductCode).matches()) {
            throw new IllegalArgumentException("KIS account number parts are invalid");
        }
    }

    @Override
    public String toString() {
        return "KisAccountNumber[cano=<redacted>, accountProductCode=<redacted>]";
    }
}
