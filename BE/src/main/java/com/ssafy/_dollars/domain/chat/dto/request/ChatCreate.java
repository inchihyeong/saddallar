package com.ssafy._dollars.domain.chat.dto.request;

import jakarta.validation.constraints.NotBlank;

public record ChatCreate(
        @NotBlank(message = "메시지는 필수입니다.")
        String message
) {}
