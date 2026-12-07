package com.ssafy._dollars.domain.chat.dto.response;

import com.ssafy._dollars.domain.chat.entity.Chat;

import java.time.LocalDateTime;

public record ChatResponse(Long chatId, String chatTitle, LocalDateTime createdAt) {

    public static ChatResponse from(Chat chat) {
        return new ChatResponse(chat.getId(), chat.getTitle(), chat.getCreatedAt());
    }
}
