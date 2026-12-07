package com.ssafy._dollars.domain.chat.ai.event;

import java.time.Clock;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.AiJobEvent;
import com.ssafy._dollars.domain.chat.entity.AiJobStatus;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.notification.AiChatNotification;
import com.ssafy._dollars.domain.chat.repository.AiJobEventRepository;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import com.ssafy._dollars.domain.order.dto.request.OrderApprovalCommand;
import com.ssafy._dollars.domain.order.service.OrderApprovalService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import lombok.RequiredArgsConstructor;
import tools.jackson.databind.ObjectMapper;

@Service
@RequiredArgsConstructor
public class AiChatEventProcessor {

    private final AiJobEventRepository aiJobEventRepository;
    private final AiJobRepository aiJobRepository;
    private final ChatRepository chatRepository;
    private final MessageRepository messageRepository;
    private final ObjectMapper objectMapper;
    private final com.fasterxml.jackson.databind.ObjectMapper hibernateJsonMapper;
    private final Clock clock;
    private final AiChatEventParser eventParser;
    private final OrderApprovalService orderApprovalService;

    @Transactional
    public AiEventProcessingResult process(AiChatEventEnvelope event) {
        return processOutcome(event).result();
    }

    @Transactional
    public AiEventProcessingOutcome processOutcome(AiChatEventEnvelope event) {
        if (aiJobEventRepository.existsByEventId(event.eventId())) {
            return new AiEventProcessingOutcome(AiEventProcessingResult.DUPLICATE, null);
        }

        Chat chat = chatRepository.findByIdForUpdate(event.chatId())
                .orElseThrow(() -> new AiEventConsistencyException("chat does not exist"));

        AiJob job = aiJobRepository.findByIdForUpdate(event.aiJobId())
                .orElseThrow(() -> new AiEventConsistencyException("AI job does not exist"));

        if (!event.chatId().equals(job.getChatId())) {
            throw new AiEventConsistencyException("AI event chat does not match AI job");
        }

        if (aiJobEventRepository.existsByEventId(event.eventId())) {
            return new AiEventProcessingOutcome(AiEventProcessingResult.DUPLICATE, null);
        }

        LocalDateTime now = LocalDateTime.now(clock);
        aiJobEventRepository.save(toAiJobEvent(event, now));

        AiEventProcessingResult result = applyBusinessEffect(event, chat, job, now);
        AiChatNotification notification = result == AiEventProcessingResult.APPLIED
                ? buildNotification(event, chat, job)
                : null;
        return new AiEventProcessingOutcome(result, notification);
    }

    private AiChatNotification buildNotification(
            AiChatEventEnvelope event,
            Chat chat,
            AiJob job
    ) {
        String terminalCode = AiEventTypes.AI_JOB_FAILED.equals(event.eventType())
                ? job.getTerminalCode()
                : null;
        Long assistantMessageId = AiEventTypes.AI_JOB_COMPLETED.equals(event.eventType())
                ? job.getAssistantMessageId()
                : null;
        UUID toolCallId = isToolEvent(event.eventType())
                ? UUID.fromString(requiredText(event.payload(), "toolCallId"))
                : null;
        String toolCode = isToolEvent(event.eventType())
                ? requiredText(event.payload(), "toolCode")
                : null;
        String publicMessage = optionalText(event.payload(), "publicMessage");

        return new AiChatNotification(
                event.eventId(),
                event.eventType(),
                chat.getUserId(),
                event.chatId(),
                event.aiJobId(),
                event.executionId(),
                event.sequenceNo(),
                job.getStatus().name(),
                assistantMessageId,
                toolCallId,
                toolCode,
                terminalCode,
                publicMessage,
                event.occurredAt()
        );
    }

    private AiEventProcessingResult applyBusinessEffect(
            AiChatEventEnvelope event,
            Chat chat,
            AiJob job,
            LocalDateTime now
    ) {
        if (AiEventTypes.AI_JOB_COMPLETED.equals(event.eventType())) {
            if (!job.isActive()) {
                return AiEventProcessingResult.LATE_RECORDED;
            }
            java.util.Optional<OrderApprovalCommand> approvalCommand = eventParser.parseApproval(event.payload());
            Message assistantMessage = messageRepository.save(Message.builder()
                    .chatId(event.chatId())
                    .role(MessageRole.ASSISTANT)
                    .content(requiredText(event.payload(), "finalAnswer"))
                    .build());
            approvalCommand.ifPresent(command -> saveApproval(chat, event, assistantMessage, command));
            job.complete(assistantMessage.getId(), now);
            return AiEventProcessingResult.APPLIED;
        }

        if (AiEventTypes.AI_JOB_FAILED.equals(event.eventType())) {
            if (!job.isActive()) {
                return AiEventProcessingResult.LATE_RECORDED;
            }
            job.fail(requiredText(event.payload(), "terminalCode"), now);
            return AiEventProcessingResult.APPLIED;
        }

        if (!job.isActive()) {
            return AiEventProcessingResult.LATE_RECORDED;
        }
        if (job.getStatus() == AiJobStatus.REQUESTED) {
            job.markProcessing(now);
        } else {
            job.touch(now);
        }
        return AiEventProcessingResult.APPLIED;
    }

    private void saveApproval(
            Chat chat,
            AiChatEventEnvelope event,
            Message assistantMessage,
            OrderApprovalCommand command
    ) {
        try {
            orderApprovalService.save(
                    chat.getUserId(),
                    event.chatId(),
                    assistantMessage.getId(),
                    command
            );
        } catch (BusinessException exception) {
            // Invalid approval business input is deterministic and must not
            // become a retrying poison Kafka record. Database/service failures
            // retain their original retry semantics.
            if (exception.getErrorCode() == ErrorCode.INVALID_INPUT
                    || exception.getErrorCode() == ErrorCode.ORDER_APPROVAL_CONFLICT) {
                throw new AiEventContractException("approval payload is invalid", exception);
            }
            throw exception;
        }
    }

    private AiJobEvent toAiJobEvent(AiChatEventEnvelope event, LocalDateTime recordedAt) {
        JsonNode payload = toHibernatePayload(event.payload());
        UUID toolCallId = null;
        String toolCode = null;
        String publicMessage = optionalText(event.payload(), "publicMessage");
        if (isToolEvent(event.eventType())) {
            toolCallId = UUID.fromString(requiredText(event.payload(), "toolCallId"));
            toolCode = requiredText(event.payload(), "toolCode");
        }
        return AiJobEvent.builder()
                .eventId(event.eventId())
                .aiJobId(event.aiJobId())
                .executionId(event.executionId())
                .eventType(event.eventType())
                .eventVersion((short) event.eventVersion())
                .producer(event.producer())
                .sequenceNo(event.sequenceNo().intValue())
                .toolCallId(toolCallId)
                .toolCode(toolCode)
                .publicMessage(publicMessage)
                .payload(payload)
                .occurredAt(LocalDateTime.ofInstant(event.occurredAt(), ZoneOffset.UTC))
                .recordedAt(recordedAt)
                .build();
    }

    private JsonNode toHibernatePayload(tools.jackson.databind.JsonNode payload) {
        try {
            return hibernateJsonMapper.readTree(objectMapper.writeValueAsString(payload));
        } catch (Exception exception) {
            throw new IllegalStateException("failed to bridge AI event payload", exception);
        }
    }

    private static boolean isToolEvent(String eventType) {
        return AiEventTypes.AI_TOOL_STARTED.equals(eventType)
                || AiEventTypes.AI_TOOL_COMPLETED.equals(eventType)
                || AiEventTypes.AI_TOOL_FAILED.equals(eventType);
    }

    private static String requiredText(tools.jackson.databind.JsonNode payload, String field) {
        tools.jackson.databind.JsonNode value = payload.get(field);
        if (value == null || !value.isTextual() || value.asText().isBlank()) {
            throw new IllegalStateException("validated AI event field is missing: " + field);
        }
        return value.asText();
    }

    private static String optionalText(tools.jackson.databind.JsonNode payload, String field) {
        tools.jackson.databind.JsonNode value = payload.get(field);
        return value == null || value.isNull() ? null : value.asText();
    }
}
