package com.ssafy._dollars.domain.account.parser;

import java.util.regex.Pattern;

import org.springframework.stereotype.Component;

@Component
public final class KisAccountNumberParser {

    private static final Pattern CANONICAL_PATTERN = Pattern.compile("\\d{8}-\\d{2}");

    public KisAccountNumber parse(String rawAccountNumber) {
        if (rawAccountNumber == null || !CANONICAL_PATTERN.matcher(rawAccountNumber).matches()) {
            throw new IllegalArgumentException("KIS account number must match NNNNNNNN-NN");
        }

        return new KisAccountNumber(
                rawAccountNumber.substring(0, 8),
                rawAccountNumber.substring(9, 11)
        );
    }
}
