package com.ssafy._dollars.domain.chat.watchdog;

import com.ssafy._dollars.domain.chat.notification.AiChatNotification;

public record AiJobTimeoutOutcome(
        AiJobTimeoutResult result,
        AiChatNotification notification
) {
}
