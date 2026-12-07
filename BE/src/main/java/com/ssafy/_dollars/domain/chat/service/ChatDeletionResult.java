package com.ssafy._dollars.domain.chat.service;

import java.util.UUID;

public record ChatDeletionResult(
        Long chatId,
        boolean activeAiJobCancelled,
        UUID cancellationEventId
) {
}
