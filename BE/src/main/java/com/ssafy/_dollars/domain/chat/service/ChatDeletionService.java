package com.ssafy._dollars.domain.chat.service;

import com.ssafy._dollars.domain.chat.cancellation.AiJobCancellationExecutor;
import com.ssafy._dollars.domain.chat.cancellation.AiJobCancellationOutcome;
import com.ssafy._dollars.domain.chat.cancellation.AiJobCancellationReason;
import com.ssafy._dollars.domain.chat.cancellation.AiJobCancellationResult;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import org.springframework.dao.DataAccessException;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.TransientDataAccessException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.transaction.annotation.Transactional;

import java.util.UUID;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Service
@RequiredArgsConstructor
public class ChatDeletionService {

    private static final String DELETE_FAILED_EVENT = "chat_delete_failed";

    private final ChatRepository chatRepository;
    private final AiJobRepository aiJobRepository;
    private final AiJobCancellationExecutor cancellationExecutor;

    @Transactional
    public ChatDeletionResult delete(Long userId, Long chatId) {
        try {
            Chat chat = chatRepository.findOwnedActiveByIdForUpdate(chatId, userId)
                    .orElseThrow(() -> missingChat(chatId));
            AiJob activeJob = aiJobRepository.findActiveByChatIdForUpdate(chatId).orElse(null);
            boolean activeAiJobCancelled = false;
            UUID cancellationEventId = null;
            if (activeJob != null) {
                AiJobCancellationOutcome cancellation = cancellationExecutor.cancel(
                        chat,
                        activeJob,
                        AiJobCancellationReason.CHAT_DELETED
                );
                activeAiJobCancelled = cancellation.result() == AiJobCancellationResult.CANCELLED;
                cancellationEventId = cancellation.eventId();
            }
            chat.delete();
            return new ChatDeletionResult(chatId, activeAiJobCancelled, cancellationEventId);
        } catch (BusinessException exception) {
            log.atWarn()
                    .addKeyValue("event", DELETE_FAILED_EVENT)
                    .addKeyValue("reason", "CHAT_NOT_FOUND")
                    .addKeyValue("chatId", chatId)
                    .log("Chat deletion rejected because the chat is missing or not owned by the user");
            throw exception;
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure("DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure("DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private BusinessException missingChat(Long chatId) {
        return new BusinessException(ErrorCode.RESOURCE_NOT_FOUND);
    }

    private BusinessException failure(
            String reason,
            RuntimeException exception,
            ErrorCode errorCode
    ) {
        log.atError()
                .addKeyValue("event", DELETE_FAILED_EVENT)
                .addKeyValue("reason", reason)
                .addKeyValue("exception_type", exception.getClass().getSimpleName())
                .setCause(exception)
                .log("Chat deletion failed");
        return new BusinessException(errorCode);
    }
}
