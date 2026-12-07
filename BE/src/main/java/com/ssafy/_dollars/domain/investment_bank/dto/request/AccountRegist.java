package com.ssafy._dollars.domain.investment_bank.dto.request;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

public record AccountRegist(
        @NotNull Integer ibId,
        @NotBlank @Size(max = 50) String accountNumber,
        @NotBlank String appKey,
        @NotBlank String secretKey
) {

    @Override
    public String toString() {
        return "AccountRegist["
                + "ibId=" + ibId
                + ", accountNumber=<redacted>"
                + ", appKey=<redacted>"
                + ", secretKey=<redacted>]";
    }
}
