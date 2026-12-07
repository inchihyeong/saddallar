package com.ssafy._dollars.domain.chat.ai;

import java.util.List;
import java.util.Objects;

public record AiContextSnapshot(
        String summary,
        List<AiContextMessage> recentMessages,
        AiContextMessage currentMessage
) {
    public AiContextSnapshot {
        recentMessages = List.copyOf(
                Objects.requireNonNull(recentMessages, "recentMessages")
        );
        Objects.requireNonNull(currentMessage, "currentMessage");
    }
}
