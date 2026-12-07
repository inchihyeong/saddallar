package com.ssafy._dollars.domain.chat.ai.event;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.BDDMockito.doAnswer;
import static org.mockito.BDDMockito.doThrow;

import java.time.LocalDateTime;
import java.util.UUID;

import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.AiJobStatus;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.repository.AiJobEventRepository;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import com.ssafy._dollars.domain.order.dto.request.OrderApprovalCommand;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;
import com.ssafy._dollars.domain.order.service.OrderApprovalService;

import jakarta.persistence.EntityManager;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

@SpringBootTest
@ActiveProfiles("test")
class AiChatEventProcessorRollbackIntegrationTest {

    private static final Long USER_ID = 7L;
    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 8, 0);

    @Autowired
    private AiChatEventProcessor processor;

    @Autowired
    private AiChatEventParser parser;

    @Autowired
    private ChatRepository chatRepository;

    @MockitoSpyBean
    private MessageRepository messageRepository;

    @Autowired
    private AiJobRepository aiJobRepository;

    @Autowired
    private AiJobEventRepository aiJobEventRepository;

    @Autowired
    private OrderApprovalRepository orderApprovalRepository;

    @MockitoSpyBean
    private OrderApprovalService orderApprovalService;

    @Autowired
    private EntityManager entityManager;

    private Chat chat;
    private AiJob job;

    @BeforeEach
    void setUp() {
        chat = chatRepository.save(Chat.builder().userId(USER_ID).title("rollback chat").build());
        Message userMessage = messageRepository.save(Message.builder()
                .chatId(chat.getId())
                .role(MessageRole.USER)
                .content("질문")
                .build());
        job = AiJob.requested(
                chat.getId(),
                userMessage.getId(),
                UUID.randomUUID(),
                NOW.plusMinutes(5),
                NOW
        );
        job.markProcessing(NOW.plusSeconds(1));
        job = aiJobRepository.save(job);
    }

    @AfterEach
    void tearDown() {
        orderApprovalRepository.deleteAll();
        aiJobEventRepository.deleteAll();
        aiJobRepository.deleteAll();
        messageRepository.deleteAll();
        chatRepository.deleteAll();
    }

    @Test
    void rollsBackEventMessageAndJobStateWhenCompletionProcessingFails() {
        UUID eventId = UUID.randomUUID();
        AiChatEventEnvelope event = parser.parse(String.valueOf(chat.getId()),
                "{" +
                        "\"eventId\":\"" + eventId + "\"," +
                        "\"eventType\":\"AI_JOB_COMPLETED\"," +
                        "\"eventVersion\":1," +
                        "\"occurredAt\":\"2026-09-18T08:00:00Z\"," +
                        "\"producer\":\"ai-agent\"," +
                        "\"chatId\":" + chat.getId() + "," +
                        "\"aiJobId\":" + job.getAiJobId() + "," +
                        "\"executionId\":\"" + UUID.randomUUID() + "\"," +
                        "\"sequenceNo\":1," +
                        "\"payload\":{\"finalAnswer\":\"답변\"}" +
                        "}");

        doAnswer(invocation -> {
            Message assistantMessage = invocation.getArgument(0, Message.class);
            entityManager.persist(assistantMessage);
            TransactionSynchronizationManager.registerSynchronization(
                    new TransactionSynchronization() {
                        @Override
                        public void beforeCommit(boolean readOnly) {
                            throw new IllegalStateException("simulated transaction commit failure");
                        }
                    }
            );
            return assistantMessage;
        }).when(messageRepository).save(any(Message.class));

        assertThatThrownBy(() -> processor.process(event))
                .isInstanceOf(IllegalStateException.class)
                .hasMessage("simulated transaction commit failure");

        entityManager.clear();

        AiJob reloadedJob = aiJobRepository.findById(job.getAiJobId()).orElseThrow();
        assertThat(reloadedJob.getStatus()).isEqualTo(AiJobStatus.PROCESSING);
        assertThat(reloadedJob.getAssistantMessageId()).isNull();
        assertThat(aiJobEventRepository.findByEventId(eventId)).isEmpty();
        assertThat(messageRepository.findAll().stream()
                .filter(message -> message.getRole() == MessageRole.ASSISTANT))
                .isEmpty();
    }

    @Test
    void rollsBackAllCompletionEffectsWhenApprovalStorageFails() {
        UUID eventId = UUID.randomUUID();
        AiChatEventEnvelope event = parser.parse(String.valueOf(chat.getId()),
                "{" +
                        "\"eventId\":\"" + eventId + "\"," +
                        "\"eventType\":\"AI_JOB_COMPLETED\"," +
                        "\"eventVersion\":1," +
                        "\"occurredAt\":\"2026-09-18T08:00:00Z\"," +
                        "\"producer\":\"ai-agent\"," +
                        "\"chatId\":" + chat.getId() + "," +
                        "\"aiJobId\":" + job.getAiJobId() + "," +
                        "\"executionId\":\"" + UUID.randomUUID() + "\"," +
                        "\"sequenceNo\":1," +
                        "\"payload\":" + approvalPayload() +
                        "}");

        doThrow(new IllegalStateException("approval save failed"))
                .when(orderApprovalService)
                .save(anyLong(), anyLong(), anyLong(), any(OrderApprovalCommand.class));

        assertThatThrownBy(() -> processor.process(event))
                .isInstanceOf(IllegalStateException.class)
                .hasMessage("approval save failed");

        entityManager.clear();

        AiJob reloadedJob = aiJobRepository.findById(job.getAiJobId()).orElseThrow();
        assertThat(reloadedJob.getStatus()).isEqualTo(AiJobStatus.PROCESSING);
        assertThat(reloadedJob.getAssistantMessageId()).isNull();
        assertThat(aiJobEventRepository.findByEventId(eventId)).isEmpty();
        assertThat(messageRepository.findAll().stream()
                .filter(message -> message.getRole() == MessageRole.ASSISTANT))
                .isEmpty();
        assertThat(orderApprovalRepository.findAll()).isEmpty();
    }

    private static String approvalPayload() {
        return "{\"finalAnswer\":\"승인 요청\",\"approval\":{" +
                "\"approvalId\":\"rollback-approval-001\",\"env\":\"real\",\"symbol\":\"012800\"," +
                "\"name\":\"대창\",\"side\":\"BUY\",\"qty\":1,\"orderType\":\"LIMIT\"," +
                "\"price\":1187,\"estimatedAmount\":1187,\"isEstimate\":false," +
                "\"expiresAt\":\"2026-09-20T11:33:00+09:00\",\"warnings\":[]}}";
    }
}
