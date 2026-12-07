package com.ssafy._dollars.domain.chat.dto.request;

import jakarta.validation.constraints.NotBlank;

public record ChatTitleUpdate(
        @NotBlank(message = "제목은 필수입니다.")
        String chatTitle
) {}
