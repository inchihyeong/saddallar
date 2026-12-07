package com.ssafy._dollars.domain.chat.service;

import com.ssafy._dollars.domain.chat.dto.response.MessageResponse;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import com.ssafy._dollars.domain.order.dto.request.OrderApprovalCommand;
import com.ssafy._dollars.domain.order.dto.response.OrderApprovalResponse;
import com.ssafy._dollars.domain.order.service.OrderApprovalService;
import com.ssafy._dollars.domain.notification.service.SseEmitterRegistry;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.TransientDataAccessException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.CannotCreateTransactionException;

import java.time.Clock;
import java.time.LocalDateTime;

@Slf4j
@Service
@RequiredArgsConstructor
public class AiReplyService {

    public static final String REPLY_EVENT = "chat.message";

    private static final String REPLY_FAILED_EVENT = "ai_reply_failed";

    private final ChatRepository chatRepository;
    private final MessageRepository messageRepository;
    private final SseEmitterRegistry sseEmitterRegistry;
    private final OrderApprovalService orderApprovalService;
    private final Clock clock;

    public MessageResponse handleReply(Long userId, Long chatId, String threadId, String content) {
        return handleReply(userId, chatId, threadId, content, null);
    }

    public MessageResponse handleReply(
            Long userId,
            Long chatId,
            String threadId,
            String content,
            OrderApprovalCommand approval
    ) {
        verifyChatOwner(userId, chatId);

        Message message = saveMessage(Message.builder()
                .chatId(chatId)
                .role(MessageRole.ASSISTANT)
                .content(content)
                .build());

        bindThread(chatId, threadId);

        OrderApprovalResponse storedApproval = approval == null
                ? null
                : orderApprovalService.save(userId, chatId, message.getId(), approval);

        MessageResponse response = MessageResponse.of(message, storedApproval);
        boolean delivered = sseEmitterRegistry.send(userId, REPLY_EVENT, response);

        log.atInfo()
                .addKeyValue("event", "ai_reply_stored")
                .addKeyValue("chatId", chatId)
                .addKeyValue("messageId", message.getId())
                .addKeyValue("contentLength", content.length())
                .addKeyValue("delivered", delivered)
                .addKeyValue("hasApproval", storedApproval != null)
                .log("AI reply stored");

        return response;
    }

    private void verifyChatOwner(Long userId, Long chatId) {
        if (chatExists(userId, chatId)) {
            return;
        }

        log.atWarn()
                .addKeyValue("event", REPLY_FAILED_EVENT)
                .addKeyValue("reason", "CHAT_NOT_FOUND")
                .addKeyValue("chatId", chatId)
                .log("AI reply rejected because the chat is missing or not owned by the user");
        throw new BusinessException(ErrorCode.RESOURCE_NOT_FOUND);
    }

    private boolean chatExists(Long userId, Long chatId) {
        try {
            return chatRepository.existsByIdAndUserIdAndDeletedFalse(chatId, userId);
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure("DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure("DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private Message saveMessage(Message message) {
        try {
            return messageRepository.saveAndFlush(message);
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure("DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure("DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private void bindThread(Long chatId, String threadId) {
        if (threadId == null || threadId.isBlank()) {
            return;
        }

        int bound;
        try {
            bound = chatRepository.bindThreadId(chatId, threadId, LocalDateTime.now(clock));
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure("DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure("DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }

        if (bound == 0) {
            log.atDebug()
                    .addKeyValue("event", "ai_reply_thread_already_bound")
                    .addKeyValue("chatId", chatId)
                    .log("Chat already has a thread id");
        }
    }

    private BusinessException failure(String reason, RuntimeException exception, ErrorCode errorCode) {
        log.atError()
                .addKeyValue("event", REPLY_FAILED_EVENT)
                .addKeyValue("reason", reason)
                .addKeyValue("exception_type", exception.getClass().getSimpleName())
                .setCause(exception)
                .log("AI reply failed");
        return new BusinessException(errorCode);
    }
}
