package com.ssafy._dollars.domain.chat.dto.response;

import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.order.dto.response.OrderApprovalResponse;

import java.time.LocalDateTime;

public record MessageResponse(
        Long messageId,
        Long chatId,
        MessageRole role,
        String content,
        LocalDateTime createdAt,
        OrderApprovalResponse approval
) {

    public static MessageResponse from(Message message) {
        return of(message, null);
    }

    public static MessageResponse of(Message message, OrderApprovalResponse approval) {
        return new MessageResponse(
                message.getId(),
                message.getChatId(),
                message.getRole(),
                message.getContent(),
                message.getCreatedAt(),
                approval
        );
    }

    public MessageResponse withApproval(OrderApprovalResponse approval) {
        return new MessageResponse(messageId, chatId, role, content, createdAt, approval);
    }
}
