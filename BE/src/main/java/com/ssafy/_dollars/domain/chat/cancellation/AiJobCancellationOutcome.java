package com.ssafy._dollars.domain.chat.cancellation;

import com.ssafy._dollars.domain.chat.notification.AiChatNotification;

import java.util.UUID;

public record AiJobCancellationOutcome(
        AiJobCancellationResult result,
        AiChatNotification notification,
        UUID eventId,
        Long aiJobId,
        String terminalCode
) {

    public AiJobCancellationOutcome(
            AiJobCancellationResult result,
            AiChatNotification notification
    ) {
        this(
                result,
                notification,
                notification == null ? null : notification.eventId(),
                notification == null ? null : notification.aiJobId(),
                notification == null ? null : notification.terminalCode()
        );
    }
}
