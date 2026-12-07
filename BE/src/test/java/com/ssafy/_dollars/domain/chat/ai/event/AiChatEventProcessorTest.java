package com.ssafy._dollars.domain.chat.ai.event;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.LocalDateTime;
import java.util.Optional;
import java.util.UUID;

import com.fasterxml.jackson.databind.json.JsonMapper;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.AiJobEvent;
import com.ssafy._dollars.domain.chat.entity.AiJobStatus;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.repository.AiJobEventRepository;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import com.ssafy._dollars.domain.order.dto.request.OrderApprovalCommand;
import com.ssafy._dollars.domain.order.service.OrderApprovalService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InOrder;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

import tools.jackson.databind.ObjectMapper;

@ExtendWith(MockitoExtension.class)
class AiChatEventProcessorTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 7, 0);
    private static final Long CHAT_ID = 100L;
    private static final Long JOB_ID = 500L;

    @Mock
    private AiJobEventRepository aiJobEventRepository;

    @Mock
    private AiJobRepository aiJobRepository;

    @Mock
    private ChatRepository chatRepository;

    @Mock
    private MessageRepository messageRepository;

    @Mock
    private OrderApprovalService orderApprovalService;

    private AiChatEventProcessor processor;
    private AiChatEventParser parser;

    @BeforeEach
    void setUp() {
        parser = new AiChatEventParser(new ObjectMapper());
        processor = new AiChatEventProcessor(
                aiJobEventRepository,
                aiJobRepository,
                chatRepository,
                messageRepository,
                new ObjectMapper(),
                JsonMapper.builder().findAndAddModules().build(),
                Clock.fixed(Instant.parse("2026-09-18T07:00:00Z"), ZoneOffset.UTC),
                parser,
                orderApprovalService
        );
        given(aiJobEventRepository.existsByEventId(any())).willReturn(false);
        lenient().when(chatRepository.findByIdForUpdate(CHAT_ID))
                .thenReturn(Optional.of(Chat.builder().userId(1L).title("chat").build()));
    }

    @Test
    void startedMovesRequestedJobToProcessingAndAppendsEvent() {
        AiJob job = requestedJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));

        AiEventProcessingOutcome outcome = processor.processOutcome(event(
                "AI_JOB_STARTED",
                "{\"publicMessage\":\"처리 시작\"}"
        ));

        assertThat(outcome.result()).isEqualTo(AiEventProcessingResult.APPLIED);
        assertThat(outcome.notification()).isNotNull();
        assertThat(outcome.notification().userId()).isEqualTo(1L);
        assertThat(outcome.notification().jobStatus()).isEqualTo("PROCESSING");
        assertThat(outcome.notification().publicMessage()).isEqualTo("처리 시작");
        assertThat(job.getStatus()).isEqualTo(AiJobStatus.PROCESSING);
        assertThat(job.getStartedAt()).isEqualTo(NOW);
        verify(aiJobEventRepository).save(any(AiJobEvent.class));
    }

    @Test
    void toolFailedAppendsEventButDoesNotFailJob() {
        AiJob job = processingJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));

        AiChatEventEnvelope event = event("AI_TOOL_FAILED", toolPayload());
        AiEventProcessingOutcome outcome = processor.processOutcome(event);

        assertThat(job.getStatus()).isEqualTo(AiJobStatus.PROCESSING);
        assertThat(job.getLastActivityAt()).isEqualTo(NOW);
        assertThat(outcome.notification().toolCallId()).isEqualTo(
                UUID.fromString("33333333-3333-3333-3333-333333333333")
        );
        assertThat(outcome.notification().toolCode()).isEqualTo("KIS_STOCK_PRICE");
        assertThat(outcome.notification().publicMessage()).isEqualTo("실패");
        ArgumentCaptor<AiJobEvent> savedEvent = ArgumentCaptor.forClass(AiJobEvent.class);
        verify(aiJobEventRepository).save(savedEvent.capture());
        assertThat(savedEvent.getValue().getToolCallId()).isEqualTo(
                UUID.fromString("33333333-3333-3333-3333-333333333333")
        );
        assertThat(savedEvent.getValue().getToolCode()).isEqualTo("KIS_STOCK_PRICE");
        assertThat(savedEvent.getValue().getPublicMessage()).isEqualTo("실패");
    }

    @Test
    void failedEventCreatesPublicSafeFailureNotification() {
        AiJob job = processingJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));

        AiEventProcessingOutcome outcome = processor.processOutcome(event(
                "AI_JOB_FAILED",
                "{\"terminalCode\":\"AI_PROVIDER_UNAVAILABLE\",\"publicMessage\":\"잠시 후 다시 시도해 주세요\"}"
        ));

        assertThat(outcome.result()).isEqualTo(AiEventProcessingResult.APPLIED);
        assertThat(outcome.notification().jobStatus()).isEqualTo("FAILED");
        assertThat(outcome.notification().terminalCode()).isEqualTo("AI_PROVIDER_UNAVAILABLE");
        assertThat(outcome.notification().assistantMessageId()).isNull();
        assertThat(outcome.notification().publicMessage()).isEqualTo("잠시 후 다시 시도해 주세요");
    }

    @Test
    void completedCreatesExactlyOneAssistantMessageAndCompletesJob() {
        AiJob job = processingJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));
        given(messageRepository.save(any(Message.class))).willAnswer(invocation -> {
            Message message = invocation.getArgument(0);
            ReflectionTestUtils.setField(message, "id", 900L);
            return message;
        });

        AiEventProcessingOutcome outcome = processor.processOutcome(
                event("AI_JOB_COMPLETED", "{\"finalAnswer\":\"최종 응답\"}"));

        assertThat(job.getStatus()).isEqualTo(AiJobStatus.COMPLETED);
        assertThat(job.getAssistantMessageId()).isEqualTo(900L);
        assertThat(outcome.notification().assistantMessageId()).isEqualTo(900L);
        assertThat(outcome.notification().jobStatus()).isEqualTo("COMPLETED");
        assertThat(outcome.notification().toString()).doesNotContain("최종 응답");
        verify(messageRepository).save(any(Message.class));
        verify(orderApprovalService, never()).save(anyLong(), anyLong(), anyLong(), any());
        InOrder order = inOrder(chatRepository, aiJobRepository, aiJobEventRepository, messageRepository);
        order.verify(chatRepository).findByIdForUpdate(CHAT_ID);
        order.verify(aiJobRepository).findByIdForUpdate(JOB_ID);
        order.verify(aiJobEventRepository).save(any(AiJobEvent.class));
        order.verify(messageRepository).save(any(Message.class));
    }

    @Test
    void completedWithApprovalStoresItAgainstTheAssistantMessageAndChatUser() {
        AiJob job = processingJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));
        given(messageRepository.save(any(Message.class))).willAnswer(invocation -> {
            Message message = invocation.getArgument(0);
            ReflectionTestUtils.setField(message, "id", 902L);
            return message;
        });

        processor.process(event("AI_JOB_COMPLETED", approvalPayload()));

        ArgumentCaptor<OrderApprovalCommand> command =
                ArgumentCaptor.forClass(OrderApprovalCommand.class);
        verify(orderApprovalService).save(eq(1L), eq(CHAT_ID), eq(902L), command.capture());
        assertThat(command.getValue().approvalId()).isEqualTo("approval-001");
        assertThat(job.getStatus()).isEqualTo(AiJobStatus.COMPLETED);
    }

    @Test
    void approvalIdCollisionBecomesPermanentContractFailure() {
        AiJob job = processingJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));
        given(messageRepository.save(any(Message.class))).willAnswer(invocation -> {
            Message message = invocation.getArgument(0);
            ReflectionTestUtils.setField(message, "id", 903L);
            return message;
        });
        org.mockito.BDDMockito.willThrow(new BusinessException(ErrorCode.ORDER_APPROVAL_CONFLICT))
                .given(orderApprovalService)
                .save(anyLong(), anyLong(), anyLong(), any(OrderApprovalCommand.class));

        assertThatThrownBy(() -> processor.process(event("AI_JOB_COMPLETED", approvalPayload())))
                .isInstanceOf(AiEventContractException.class);
    }

    @Test
    void requestedJobCanCompleteWithoutAStartedEvent() {
        AiJob job = requestedJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));
        given(messageRepository.save(any(Message.class))).willAnswer(invocation -> {
            Message message = invocation.getArgument(0);
            ReflectionTestUtils.setField(message, "id", 901L);
            return message;
        });

        processor.process(event("AI_JOB_COMPLETED", "{\"finalAnswer\":\"바로 완료\"}"));

        assertThat(job.getStatus()).isEqualTo(AiJobStatus.COMPLETED);
        assertThat(job.getAssistantMessageId()).isEqualTo(901L);
    }

    @Test
    void secondCompletionEventIsRecordedButCannotReplaceFirstAssistantMessage() {
        AiJob job = processingJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));
        given(messageRepository.save(any(Message.class))).willAnswer(invocation -> {
            Message message = invocation.getArgument(0);
            ReflectionTestUtils.setField(message, "id", 900L);
            return message;
        });

        processor.process(event("AI_JOB_COMPLETED", "{\"finalAnswer\":\"첫 응답\"}"));
        processor.process(event("AI_JOB_COMPLETED", "{\"finalAnswer\":\"늦은 응답\"}"));

        assertThat(job.getStatus()).isEqualTo(AiJobStatus.COMPLETED);
        assertThat(job.getAssistantMessageId()).isEqualTo(900L);
        verify(messageRepository).save(any(Message.class));
        verify(aiJobEventRepository, org.mockito.Mockito.times(2)).save(any(AiJobEvent.class));
    }

    @Test
    void exactDuplicateIsAcknowledgableWithoutAnyDatabaseMutation() {
        AiChatEventEnvelope event = event("AI_JOB_STARTED", "{}");
        given(aiJobEventRepository.existsByEventId(event.eventId())).willReturn(true);

        AiEventProcessingOutcome outcome = processor.processOutcome(event);

        assertThat(outcome.result()).isEqualTo(AiEventProcessingResult.DUPLICATE);
        assertThat(outcome.notification()).isNull();
        verify(chatRepository, never()).findByIdForUpdate(anyLong());
        verify(aiJobRepository, never()).findByIdForUpdate(anyLong());
        verify(aiJobEventRepository, never()).save(any());
        verify(messageRepository, never()).save(any());
        verify(orderApprovalService, never()).save(anyLong(), anyLong(), anyLong(), any());
    }

    @Test
    void exactDuplicateWithApprovalDoesNotStoreApproval() {
        AiChatEventEnvelope event = event("AI_JOB_COMPLETED", approvalPayload());
        given(aiJobEventRepository.existsByEventId(event.eventId())).willReturn(true);

        AiEventProcessingOutcome outcome = processor.processOutcome(event);

        assertThat(outcome.result()).isEqualTo(AiEventProcessingResult.DUPLICATE);
        verify(orderApprovalService, never()).save(anyLong(), anyLong(), anyLong(), any());
    }

    @Test
    void failedThenCompletedKeepsFailedAsFirstTerminalState() {
        AiJob job = processingJob();
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));

        processor.process(event("AI_JOB_FAILED", "{\"terminalCode\":\"AI_PROVIDER_UNAVAILABLE\"}"));
        processor.process(event("AI_JOB_COMPLETED", "{\"finalAnswer\":\"늦은 응답\"}"));

        assertThat(job.getStatus()).isEqualTo(AiJobStatus.FAILED);
        assertThat(job.getTerminalCode()).isEqualTo("AI_PROVIDER_UNAVAILABLE");
        verify(messageRepository, never()).save(any());
        verify(aiJobEventRepository, org.mockito.Mockito.times(2)).save(any(AiJobEvent.class));
    }

    @Test
    void cancelledJobRecordsLateCompletionWithoutCreatingAssistantMessage() {
        AiJob job = requestedJob();
        job.cancel("USER_CANCELLED", NOW.minusSeconds(1));
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));

        AiEventProcessingOutcome outcome = processor.processOutcome(
                event("AI_JOB_COMPLETED", "{\"finalAnswer\":\"늦은 응답\"}")
        );

        assertThat(outcome.result()).isEqualTo(AiEventProcessingResult.LATE_RECORDED);
        assertThat(outcome.notification()).isNull();
        assertThat(job.getStatus()).isEqualTo(AiJobStatus.CANCELLED);
        verify(messageRepository, never()).save(any());
        verify(aiJobEventRepository).save(any(AiJobEvent.class));
        verify(orderApprovalService, never()).save(anyLong(), anyLong(), anyLong(), any());
    }

    @Test
    void mismatchedJobChatIsPermanentConsistencyRejection() {
        AiJob job = requestedJob();
        ReflectionTestUtils.setField(job, "chatId", 200L);
        given(aiJobRepository.findByIdForUpdate(JOB_ID)).willReturn(Optional.of(job));

        assertThatThrownBy(() -> processor.process(event("AI_JOB_STARTED", "{}")))
                .isInstanceOf(AiEventConsistencyException.class);

        verify(aiJobEventRepository, never()).save(any());
        verify(messageRepository, never()).save(any());
    }

    private AiJob requestedJob() {
        AiJob job = AiJob.requested(CHAT_ID, 700L, UUID.randomUUID(), NOW.plusMinutes(5), NOW.minusSeconds(1));
        ReflectionTestUtils.setField(job, "aiJobId", JOB_ID);
        return job;
    }

    private AiJob processingJob() {
        AiJob job = requestedJob();
        job.markProcessing(NOW.minusSeconds(1));
        return job;
    }

    private AiChatEventEnvelope event(String eventType, String payload) {
        return parser.parse("100", "{" +
                "\"eventId\":\"" + UUID.randomUUID() + "\"," +
                "\"eventType\":\"" + eventType + "\"," +
                "\"eventVersion\":1," +
                "\"occurredAt\":\"2026-09-18T07:00:00Z\"," +
                "\"producer\":\"ai-agent\"," +
                "\"chatId\":100," +
                "\"aiJobId\":500," +
                "\"executionId\":\"" + UUID.randomUUID() + "\"," +
                "\"sequenceNo\":1," +
                "\"payload\":" + payload +
                "}");
    }

    private static String toolPayload() {
        return "{\"toolCallId\":\"33333333-3333-3333-3333-333333333333\",\"toolCode\":\"KIS_STOCK_PRICE\",\"publicMessage\":\"실패\"}";
    }

    private static String approvalPayload() {
        return "{\"finalAnswer\":\"승인 요청\",\"approval\":{" +
                "\"approvalId\":\"approval-001\",\"env\":\"real\",\"symbol\":\"012800\"," +
                "\"name\":\"대창\",\"side\":\"BUY\",\"qty\":1,\"orderType\":\"LIMIT\"," +
                "\"price\":1187,\"estimatedAmount\":1187,\"isEstimate\":false," +
                "\"referencePrice\":1187,\"worstCaseAmount\":1187,\"isFullSell\":false," +
                "\"profitLoss\":null,\"profitLossRate\":null," +
                "\"expiresAt\":\"2026-09-20T11:33:00+09:00\",\"warnings\":[]}}";
    }
}
