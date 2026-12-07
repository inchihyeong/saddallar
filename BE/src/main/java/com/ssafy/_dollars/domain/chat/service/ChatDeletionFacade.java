package com.ssafy._dollars.domain.chat.service;

import org.springframework.stereotype.Service;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Service
@RequiredArgsConstructor
public class ChatDeletionFacade {

    private final ChatDeletionService deletionService;

    public void delete(Long userId, Long chatId) {
        ChatDeletionResult result = deletionService.delete(userId, chatId);

        if (result.activeAiJobCancelled()) {
            log.atInfo()
                    .addKeyValue("event", "ai_job_cancelled_by_chat_delete")
                    .addKeyValue("eventId", result.cancellationEventId())
                    .addKeyValue("userId", userId)
                    .addKeyValue("chatId", result.chatId())
                    .log("AI job cancelled by chat deletion after commit");
        }

        log.atInfo()
                .addKeyValue("event", "chat_delete_completed")
                .addKeyValue("userId", userId)
                .addKeyValue("chatId", result.chatId())
                .addKeyValue("activeAiJobCancelled", result.activeAiJobCancelled())
                .addKeyValue("cancellationEventId", result.cancellationEventId())
                .log("Chat deleted after commit");
    }
}
