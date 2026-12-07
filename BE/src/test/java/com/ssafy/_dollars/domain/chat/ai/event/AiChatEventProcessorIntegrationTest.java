package com.ssafy._dollars.domain.chat.ai.event;

import static org.assertj.core.api.Assertions.assertThat;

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
import com.ssafy._dollars.domain.chat.service.MessageService;
import com.ssafy._dollars.domain.order.entity.ApprovalStatus;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;

@SpringBootTest
@ActiveProfiles("test")
class AiChatEventProcessorIntegrationTest {

    private static final Long USER_ID = 1L;
    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 7, 0);

    @Autowired
    private AiChatEventProcessor processor;

    @Autowired
    private AiChatEventParser parser;

    @Autowired
    private ChatRepository chatRepository;

    @Autowired
    private MessageRepository messageRepository;

    @Autowired
    private AiJobRepository aiJobRepository;

    @Autowired
    private AiJobEventRepository aiJobEventRepository;

    @Autowired
    private OrderApprovalRepository orderApprovalRepository;

    @Autowired
    private MessageService messageService;

    private Chat chat;
    private AiJob job;

    @BeforeEach
    void setUp() {
        chat = chatRepository.save(Chat.builder().userId(USER_ID).title("AI chat").build());
        Message userMessage = messageRepository.save(Message.builder()
                .chatId(chat.getId())
                .role(MessageRole.USER)
                .content("질문")
                .build());
        job = aiJobRepository.save(AiJob.requested(
                chat.getId(),
                userMessage.getId(),
                UUID.randomUUID(),
                NOW.plusMinutes(5),
                NOW
        ));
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
    void persistsStartedAndCompletedEffectsInTheSameDatabaseModel() {
        processor.process(event("AI_JOB_STARTED", "{}", UUID.randomUUID()));
        processor.process(event("AI_JOB_COMPLETED", "{\"finalAnswer\":\"최종 답변\"}", UUID.randomUUID()));

        AiJob reloaded = aiJobRepository.findById(job.getAiJobId()).orElseThrow();
        assertThat(reloaded.getStatus()).isEqualTo(AiJobStatus.COMPLETED);
        assertThat(reloaded.getAssistantMessageId()).isNotNull();
        assertThat(aiJobEventRepository.findAll()).hasSize(2);
        assertThat(messageRepository.findAll().stream()
                .filter(message -> message.getRole() == MessageRole.ASSISTANT))
                .hasSize(1);
    }

    @Test
    void exactDuplicateDoesNotCreateAnotherEventOrAssistantMessage() {
        UUID eventId = UUID.randomUUID();
        AiChatEventEnvelope event = event("AI_JOB_COMPLETED", "{\"finalAnswer\":\"최종 답변\"}", eventId);

        assertThat(processor.process(event)).isEqualTo(AiEventProcessingResult.APPLIED);
        assertThat(processor.process(event)).isEqualTo(AiEventProcessingResult.DUPLICATE);

        assertThat(aiJobEventRepository.findAll()).hasSize(1);
        assertThat(messageRepository.findAll().stream()
                .filter(message -> message.getRole() == MessageRole.ASSISTANT))
                .hasSize(1);
    }

    @Test
    void completionApprovalIsStoredAndExposedOnTheAssistantMessage() {
        processor.process(event("AI_JOB_COMPLETED", approvalPayload(), UUID.randomUUID()));

        AiJob reloaded = aiJobRepository.findById(job.getAiJobId()).orElseThrow();
        assertThat(reloaded.getStatus()).isEqualTo(AiJobStatus.COMPLETED);
        assertThat(reloaded.getAssistantMessageId()).isNotNull();

        var approvals = orderApprovalRepository.findByMessageIdIn(
                java.util.List.of(reloaded.getAssistantMessageId())
        );
        assertThat(approvals).hasSize(1);
        assertThat(approvals.get(0).getApprovalId()).isEqualTo("approval-001");
        assertThat(approvals.get(0).getMessageId()).isEqualTo(reloaded.getAssistantMessageId());
        assertThat(approvals.get(0).getChatId()).isEqualTo(chat.getId());
        assertThat(approvals.get(0).getUserId()).isEqualTo(USER_ID);
        assertThat(approvals.get(0).getStatus()).isEqualTo(ApprovalStatus.READY);

        assertThat(messageService.getMessages(USER_ID, chat.getId(), null, 20).messages())
                .filteredOn(message -> message.messageId().equals(reloaded.getAssistantMessageId()))
                .singleElement()
                .satisfies(message -> assertThat(message.approval()).isNotNull());
    }

    private AiChatEventEnvelope event(String type, String payload, UUID eventId) {
        return parser.parse(String.valueOf(chat.getId()), "{" +
                "\"eventId\":\"" + eventId + "\"," +
                "\"eventType\":\"" + type + "\"," +
                "\"eventVersion\":1," +
                "\"occurredAt\":\"2026-09-18T07:00:00Z\"," +
                "\"producer\":\"ai-agent\"," +
                "\"chatId\":" + chat.getId() + "," +
                "\"aiJobId\":" + job.getAiJobId() + "," +
                "\"executionId\":\"" + UUID.randomUUID() + "\"," +
                "\"sequenceNo\":1," +
                "\"payload\":" + payload +
                "}");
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
