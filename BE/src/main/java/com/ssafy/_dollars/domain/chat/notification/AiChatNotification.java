package com.ssafy._dollars.domain.chat.notification;

import java.time.Instant;
import java.util.UUID;

public record AiChatNotification(
        UUID eventId,
        String eventType,
        Long userId,
        Long chatId,
        Long aiJobId,
        UUID executionId,
        Long sequenceNo,
        String jobStatus,
        Long assistantMessageId,
        UUID toolCallId,
        String toolCode,
        String terminalCode,
        String publicMessage,
        Instant occurredAt
) {
}
