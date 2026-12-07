package com.ssafy._dollars.domain.chat.ai;

import java.util.Objects;

public record AiContextMessage(
        Long messageId,
        String role,
        String content
) {
    public AiContextMessage {
        Objects.requireNonNull(messageId, "messageId");
        Objects.requireNonNull(role, "role");
        Objects.requireNonNull(content, "content");
    }
}
