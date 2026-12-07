package com.ssafy._dollars.domain.chat.dto.request;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

public record MessageCreate(
        @NotBlank(message = "메시지는 필수입니다.")
        @Size(max = MessageCreate.CONTENT_MAX_LENGTH, message = "메시지는 4000자를 넘을 수 없습니다.")
        String content
) {

    public static final int CONTENT_MAX_LENGTH = 4000;
}
