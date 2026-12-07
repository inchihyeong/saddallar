package com.ssafy._dollars.domain.chat.ai.event;

import com.ssafy._dollars.domain.chat.notification.AiChatNotification;

public record AiEventProcessingOutcome(
        AiEventProcessingResult result,
        AiChatNotification notification
) {

    public boolean hasNotification() {
        return notification != null;
    }
}
