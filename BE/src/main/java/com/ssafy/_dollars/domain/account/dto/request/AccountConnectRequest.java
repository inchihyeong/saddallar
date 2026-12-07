package com.ssafy._dollars.domain.account.dto.request;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;

public record AccountConnectRequest(
        @NotNull(message = "증권사 ID는 필수입니다.")
        @Positive(message = "증권사 ID는 양수여야 합니다.")
        Integer ibId,

        @NotBlank(message = "거래 환경은 필수입니다.")
        @Pattern(regexp = "^(real|demo)$", message = "거래 환경은 real 또는 demo여야 합니다.")
        String tradingEnvironment,

        @NotBlank(message = "계좌번호는 필수입니다.")
        @Pattern(regexp = "^\\d{8}-\\d{2}$", message = "계좌번호는 NNNNNNNN-NN 형식이어야 합니다.")
        String accountNumber,

        @NotBlank(message = "App Key는 필수입니다.")
        @Size(max = 4096, message = "App Key는 4096자 이하여야 합니다.")
        String appKey,

        @NotBlank(message = "Secret Key는 필수입니다.")
        @Size(max = 4096, message = "Secret Key는 4096자 이하여야 합니다.")
        String secretKey
) {

    @Override
    public String toString() {
        return "AccountConnectRequest["
                + "ibId=" + ibId
                + ", tradingEnvironment=" + tradingEnvironment
                + ", accountNumber=<redacted>"
                + ", appKey=<redacted>"
                + ", secretKey=<redacted>]";
    }
}
