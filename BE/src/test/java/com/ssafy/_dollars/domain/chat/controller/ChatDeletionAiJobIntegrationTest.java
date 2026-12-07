package com.ssafy._dollars.domain.chat.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.LocalDateTime;
import java.util.UUID;

import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.chat.ai.event.AiChatEventEnvelope;
import com.ssafy._dollars.domain.chat.ai.event.AiChatEventParser;
import com.ssafy._dollars.domain.chat.ai.event.AiChatEventProcessor;
import com.ssafy._dollars.domain.chat.cancellation.AiJobCancellationExecutor;
import com.ssafy._dollars.domain.chat.cancellation.AiJobCancellationReason;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.chat.constant.AiJobTerminalCodes;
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
import com.ssafy._dollars.domain.user.entity.Role;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.HttpHeaders;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.MockMvc;

@SpringBootTest
@ActiveProfiles("test")
@AutoConfigureMockMvc
class ChatDeletionAiJobIntegrationTest {

    private static final Long USER_ID = 51L;
    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 12, 0);

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private JwtProvider jwtProvider;

    @Autowired
    private ChatRepository chatRepository;

    @Autowired
    private MessageRepository messageRepository;

    @Autowired
    private AiJobRepository aiJobRepository;

    @Autowired
    private AiJobEventRepository aiJobEventRepository;

    @Autowired
    private AiChatEventParser parser;

    @Autowired
    private AiChatEventProcessor processor;

    @MockitoSpyBean
    private AiJobCancellationExecutor cancellationExecutor;

    @AfterEach
    void cleanUp() {
        aiJobEventRepository.deleteAll();
        aiJobRepository.deleteAll();
        messageRepository.deleteAll();
        chatRepository.deleteAll();
    }

    @Test
    void deletingChatCancelsActiveJobInTheSameTransaction() throws Exception {
        Fixture fixture = activeFixture();

        mockMvc.perform(delete("/api/v1/chats/" + fixture.chat().getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(USER_ID)))
                .andExpect(status().isNoContent());

        assertThat(chatRepository.findById(fixture.chat().getId()).orElseThrow().isDeleted())
                .isTrue();
        AiJob job = aiJobRepository.findById(fixture.job().getAiJobId()).orElseThrow();
        assertThat(job.getStatus()).isEqualTo(AiJobStatus.CANCELLED);
        assertThat(job.getTerminalCode()).isEqualTo(AiJobTerminalCodes.CHAT_DELETED);
        assertThat(aiJobEventRepository.findAll()).extracting(AiJobEvent::getEventType)
                .containsExactly(AiEventTypes.AI_JOB_CANCELLED);
    }

    @Test
    void deletingChatWithTerminalJobDoesNotCreateCancellationEvent() throws Exception {
        Fixture fixture = terminalFixture();

        mockMvc.perform(delete("/api/v1/chats/" + fixture.chat().getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(USER_ID)))
                .andExpect(status().isNoContent());

        assertThat(chatRepository.findById(fixture.chat().getId()).orElseThrow().isDeleted())
                .isTrue();
        assertThat(aiJobRepository.findById(fixture.job().getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.FAILED);
        assertThat(aiJobEventRepository.findAll()).isEmpty();
    }

    @Test
    void lateCompletionAfterChatDeletionIsRecordedWithoutAssistantMessageOrNotification() throws Exception {
        Fixture fixture = activeFixture();

        mockMvc.perform(delete("/api/v1/chats/" + fixture.chat().getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(USER_ID)))
                .andExpect(status().isNoContent());

        processor.process(completionEvent(fixture));

        assertThat(aiJobRepository.findById(fixture.job().getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.CANCELLED);
        assertThat(messageRepository.findAll().stream()
                .filter(message -> message.getRole() == MessageRole.ASSISTANT))
                .isEmpty();
        assertThat(aiJobEventRepository.findAll()).hasSize(2);
    }

    @Test
    void chatDeletionRollsBackChatAndCancellationWhenTheTransactionFails() throws Exception {
        Fixture fixture = activeFixture();
        doAnswer(invocation -> {
            invocation.callRealMethod();
            throw new IllegalStateException("forced transaction failure");
        }).when(cancellationExecutor).cancel(
                any(), any(), eq(AiJobCancellationReason.CHAT_DELETED));

        mockMvc.perform(delete("/api/v1/chats/" + fixture.chat().getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(USER_ID)))
                .andExpect(status().isInternalServerError());

        assertThat(chatRepository.findById(fixture.chat().getId()).orElseThrow().isDeleted())
                .isFalse();
        assertThat(aiJobRepository.findById(fixture.job().getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.REQUESTED);
        assertThat(aiJobEventRepository.findAll()).isEmpty();
    }

    private Fixture activeFixture() {
        Chat chat = chatRepository.saveAndFlush(Chat.builder()
                .userId(USER_ID)
                .title("deletion test")
                .build());
        Message message = messageRepository.saveAndFlush(Message.builder()
                .chatId(chat.getId())
                .role(MessageRole.USER)
                .content("question")
                .build());
        AiJob job = aiJobRepository.saveAndFlush(AiJob.requested(
                chat.getId(),
                message.getId(),
                UUID.randomUUID(),
                NOW.plusMinutes(5),
                NOW
        ));
        return new Fixture(chat, message, job);
    }

    private Fixture terminalFixture() {
        Fixture fixture = activeFixture();
        fixture.job().fail(AiJobTerminalCodes.AI_JOB_TIMEOUT, NOW.plusSeconds(1));
        aiJobRepository.saveAndFlush(fixture.job());
        return fixture;
    }

    private AiChatEventEnvelope completionEvent(Fixture fixture) {
        UUID eventId = UUID.randomUUID();
        String value = "{"
                + "\"eventId\":\"" + eventId + "\","
                + "\"eventType\":\"" + AiEventTypes.AI_JOB_COMPLETED + "\","
                + "\"eventVersion\":1,"
                + "\"occurredAt\":\"2026-09-18T12:00:02Z\","
                + "\"producer\":\"ai-agent\","
                + "\"chatId\":" + fixture.chat().getId() + ","
                + "\"aiJobId\":" + fixture.job().getAiJobId() + ","
                + "\"executionId\":\"" + UUID.randomUUID() + "\","
                + "\"sequenceNo\":1,"
                + "\"payload\":{\"finalAnswer\":\"late answer\"}}";
        return parser.parse(String.valueOf(fixture.chat().getId()), value);
    }

    private String bearer(Long userId) {
        return "Bearer " + jwtProvider.createAccessToken(userId, Role.USER);
    }

    private record Fixture(Chat chat, Message message, AiJob job) {
    }
}
