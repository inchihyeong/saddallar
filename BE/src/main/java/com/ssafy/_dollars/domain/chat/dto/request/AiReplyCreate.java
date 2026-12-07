package com.ssafy._dollars.domain.chat.dto.request;

import com.ssafy._dollars.domain.order.dto.request.OrderApprovalCommand;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

public record AiReplyCreate(
        @NotNull(message = "채팅방 아이디는 필수입니다.")
        Long chatId,

        @NotBlank(message = "메시지는 필수입니다.")
        @Size(max = AiReplyCreate.CONTENT_MAX_LENGTH, message = "메시지는 4000자를 넘을 수 없습니다.")
        String content,

        @Size(max = AiReplyCreate.THREAD_ID_MAX_LENGTH, message = "스레드 아이디는 64자를 넘을 수 없습니다.")
        String threadId,

        @Valid
        OrderApprovalCommand approval
) {

    public static final int CONTENT_MAX_LENGTH = 4000;
    public static final int THREAD_ID_MAX_LENGTH = 64;
}
