package com.ssafy._dollars.domain.order.dto.request;

import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

import java.math.BigDecimal;
import java.util.List;

public record OrderApprovalCommand(
        @NotBlank
        @Size(max = 64)
        String approvalId,

        @NotBlank
        String env,

        @NotBlank
        @Size(max = 20)
        String symbol,

        @Size(max = 50)
        String name,

        @NotBlank
        String side,

        @NotNull
        @Min(1)
        Integer qty,

        @NotBlank
        String orderType,

        Long price,

        @NotNull
        Long estimatedAmount,

        Boolean isEstimate,

        Long referencePrice,

        Long worstCaseAmount,

        Boolean isFullSell,

        Long profitLoss,

        BigDecimal profitLossRate,

        List<String> warnings,

        @NotBlank
        String expiresAt
) {
}
