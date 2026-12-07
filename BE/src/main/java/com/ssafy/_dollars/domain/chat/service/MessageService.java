package com.ssafy._dollars.domain.chat.service;

import com.ssafy._dollars.domain.chat.dto.response.MessagePageResponse;
import com.ssafy._dollars.domain.chat.dto.response.MessageResponse;
import com.ssafy._dollars.domain.chat.ai.AiContextSnapshot;
import com.ssafy._dollars.domain.chat.ai.AiContextSnapshotFactory;
import com.ssafy._dollars.domain.chat.ai.AiResponseRequestedEventFactory;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.entity.OutboxEvent;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import com.ssafy._dollars.domain.chat.repository.OutboxEventRepository;
import com.ssafy._dollars.domain.order.dto.response.OrderApprovalResponse;
import com.ssafy._dollars.domain.order.service.OrderApprovalService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.TransientDataAccessException;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Slice;
import org.springframework.stereotype.Service;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.transaction.annotation.Transactional;

import java.time.Clock;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.UUID;
import java.util.Map;

@Slf4j
@Service
@RequiredArgsConstructor
public class MessageService {

    private static final String SEND_FAILED_EVENT = "message_send_failed";
    private static final String LIST_FAILED_EVENT = "message_list_failed";
    private static final Duration AI_JOB_TIMEOUT = Duration.ofMinutes(5);

    private final ChatRepository chatRepository;
    private final MessageRepository messageRepository;
    private final AiJobRepository aiJobRepository;
    private final OutboxEventRepository outboxEventRepository;
    private final AiContextSnapshotFactory aiContextSnapshotFactory;
    private final AiResponseRequestedEventFactory aiResponseRequestedEventFactory;
    private final Clock clock;
    private final OrderApprovalService orderApprovalService;

    @Transactional
    public MessageResponse send(Long userId, Long chatId, String content) {
        Chat chat = findOwnedChatForUpdate(userId, chatId);

        if (hasActiveAiJob(chat.getId())) {
            throw new BusinessException(ErrorCode.CHAT_AI_JOB_IN_PROGRESS);
        }

        LocalDateTime now = LocalDateTime.now(clock);

        Message message = saveMessage(Message.builder()
                .chatId(chatId)
                .role(MessageRole.USER)
                .content(content)
                .build());

        AiContextSnapshot context = aiContextSnapshotFactory.create(chatId, message);
        UUID requestEventId = UUID.randomUUID();
        LocalDateTime deadlineAt = now.plus(AI_JOB_TIMEOUT);

        AiJob aiJob = aiJobRepository.save(AiJob.requested(
                chatId,
                message.getId(),
                requestEventId,
                deadlineAt,
                now
        ));

        OutboxEvent outboxEvent = aiResponseRequestedEventFactory.create(
                requestEventId,
                aiJob,
                userId,
                message,
                context,
                now,
                deadlineAt
        );
        outboxEventRepository.save(outboxEvent);

        log.atInfo()
                .addKeyValue("event", "message_send_completed")
                .addKeyValue("chatId", chatId)
                .addKeyValue("messageId", message.getId())
                .addKeyValue("aiJobId", aiJob.getAiJobId())
                .addKeyValue("requestEventId", requestEventId)
                .addKeyValue("contentLength", content.length())
                .log("Message sent");

        return MessageResponse.from(message);
    }

    private Chat findOwnedChatForUpdate(Long userId, Long chatId) {
        try {
            return chatRepository.findOwnedActiveByIdForUpdate(chatId, userId)
                    .orElseThrow(() -> chatNotFound(chatId));
        } catch (BusinessException exception) {
            throw exception;
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure(SEND_FAILED_EVENT, "DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure(SEND_FAILED_EVENT, "DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private boolean hasActiveAiJob(Long chatId) {
        try {
            return aiJobRepository.findActiveByChatIdForUpdate(chatId).isPresent();
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure(SEND_FAILED_EVENT, "DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure(SEND_FAILED_EVENT, "DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private BusinessException chatNotFound(Long chatId) {
        log.atWarn()
                .addKeyValue("event", SEND_FAILED_EVENT)
                .addKeyValue("reason", "CHAT_NOT_FOUND")
                .addKeyValue("chatId", chatId)
                .log("Message request rejected because the chat is missing or not owned by the user");
        return new BusinessException(ErrorCode.RESOURCE_NOT_FOUND);
    }

    public MessagePageResponse getMessages(Long userId, Long chatId, Long cursor, int size) {
        verifyChatOwner(userId, chatId, LIST_FAILED_EVENT);

        long cursorId = cursor == null ? Long.MAX_VALUE : cursor;
        Slice<Message> slice = findMessages(chatId, cursorId, size);

        List<MessageResponse> newestFirst = withApprovals(slice.getContent().stream()
                .map(MessageResponse::from)
                .toList());
        Long nextCursor = slice.hasNext()
                ? newestFirst.get(newestFirst.size() - 1).messageId()
                : null;

        List<MessageResponse> oldestFirst = new ArrayList<>(newestFirst);
        Collections.reverse(oldestFirst);

        return new MessagePageResponse(oldestFirst, nextCursor, slice.hasNext());
    }

    private List<MessageResponse> withApprovals(List<MessageResponse> messages) {
        List<Long> messageIds = messages.stream()
                .map(MessageResponse::messageId)
                .toList();
        Map<Long, OrderApprovalResponse> approvals = orderApprovalService.findByMessageIds(messageIds);

        if (approvals.isEmpty()) {
            return messages;
        }

        return messages.stream()
                .map(message -> {
                    OrderApprovalResponse approval = approvals.get(message.messageId());
                    return approval == null ? message : message.withApproval(approval);
                })
                .toList();
    }

    private void verifyChatOwner(Long userId, Long chatId, String failedEvent) {
        if (chatExists(userId, chatId, failedEvent)) {
            return;
        }

        log.atWarn()
                .addKeyValue("event", failedEvent)
                .addKeyValue("reason", "CHAT_NOT_FOUND")
                .addKeyValue("chatId", chatId)
                .log("Message request rejected because the chat is missing or not owned by the user");
        throw new BusinessException(ErrorCode.RESOURCE_NOT_FOUND);
    }

    private boolean chatExists(Long userId, Long chatId, String failedEvent) {
        try {
            return chatRepository.existsByIdAndUserIdAndDeletedFalse(chatId, userId);
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure(failedEvent, "DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure(failedEvent, "DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private Message saveMessage(Message message) {
        try {
            return messageRepository.save(message);
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure(SEND_FAILED_EVENT, "DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure(SEND_FAILED_EVENT, "DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private Slice<Message> findMessages(Long chatId, long cursorId, int size) {
        try {
            return messageRepository.findByChatIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                    chatId,
                    cursorId,
                    PageRequest.of(0, size)
            );
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure(LIST_FAILED_EVENT, "DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure(LIST_FAILED_EVENT, "DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private BusinessException failure(
            String event,
            String reason,
            RuntimeException exception,
            ErrorCode errorCode
    ) {
        log.atError()
                .addKeyValue("event", event)
                .addKeyValue("reason", reason)
                .addKeyValue("exception_type", exception.getClass().getSimpleName())
                .setCause(exception)
                .log("Message request failed");
        return new BusinessException(errorCode);
    }
}
