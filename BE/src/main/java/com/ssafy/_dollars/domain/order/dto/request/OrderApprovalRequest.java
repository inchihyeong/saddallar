package com.ssafy._dollars.domain.order.dto.request;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/**
 * Approves the immutable approval already stored by the server.
 * Client-supplied order details are intentionally not accepted.
 */
public record OrderApprovalRequest(
        @NotBlank
        @Size(max = 64)
        String approvalId
) {
}
