package com.ssafy._dollars.domain.chat.cancellation;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.doAnswer;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.LocalDateTime;
import java.util.UUID;

import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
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
import com.ssafy._dollars.domain.chat.notification.AiChatNotificationPublisher;
import com.ssafy._dollars.domain.user.entity.Role;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.HttpHeaders;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.MockMvc;

@SpringBootTest
@ActiveProfiles("test")
@AutoConfigureMockMvc
class AiJobCancellationIntegrationTest {

    private static final Long ME = 41L;
    private static final Long OTHER = 42L;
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

    @MockitoBean
    private AiChatNotificationPublisher notificationPublisher;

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
    void cancelsActiveJobAndRepeatedCancelIsIdempotent() throws Exception {
        Fixture fixture = fixture(ME, AiJobStatus.REQUESTED);

        cancel(fixture, ME)
                .andExpect(status().isNoContent());

        AiJob cancelled = aiJobRepository.findById(fixture.job().getAiJobId()).orElseThrow();
        assertThat(cancelled.getStatus()).isEqualTo(AiJobStatus.CANCELLED);
        assertThat(cancelled.getTerminalCode()).isEqualTo(AiJobTerminalCodes.USER_CANCELLED);
        assertThat(aiJobEventRepository.findAll()).extracting(AiJobEvent::getEventType)
                .containsExactly(AiEventTypes.AI_JOB_CANCELLED);

        cancel(fixture, ME)
                .andExpect(status().isNoContent());

        assertThat(aiJobEventRepository.findAll()).hasSize(1);
    }

    @Test
    void terminalJobCancelReturns204WithoutChangingTerminalState() throws Exception {
        Fixture fixture = fixture(ME, AiJobStatus.COMPLETED);

        cancel(fixture, ME)
                .andExpect(status().isNoContent());

        AiJob job = aiJobRepository.findById(fixture.job().getAiJobId()).orElseThrow();
        assertThat(job.getStatus()).isEqualTo(AiJobStatus.COMPLETED);
        assertThat(aiJobEventRepository.findAll()).isEmpty();
    }

    @Test
    void rejectsMissingOrForeignCancellationTarget() throws Exception {
        Fixture ownFixture = fixture(ME, AiJobStatus.PROCESSING);

        mockMvc.perform(post("/api/v1/chats/999999/messages/" + ownFixture.message().getId() + "/cancel")
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.error.code").value("RESOURCE_NOT_FOUND"));

        Fixture otherFixture = fixture(OTHER, AiJobStatus.PROCESSING);
        mockMvc.perform(post("/api/v1/chats/" + otherFixture.chat().getId()
                        + "/messages/" + otherFixture.message().getId() + "/cancel")
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.error.code").value("RESOURCE_NOT_FOUND"));

        assertThat(aiJobRepository.findById(ownFixture.job().getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.PROCESSING);
        assertThat(aiJobRepository.findById(otherFixture.job().getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.PROCESSING);

        Fixture sameUserOtherChat = fixture(ME, AiJobStatus.PROCESSING);
        mockMvc.perform(post("/api/v1/chats/" + ownFixture.chat().getId()
                        + "/messages/" + sameUserOtherChat.message().getId() + "/cancel")
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.error.code").value("RESOURCE_NOT_FOUND"));

        assertThat(aiJobRepository.findById(ownFixture.job().getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.PROCESSING);
        assertThat(aiJobRepository.findById(sameUserOtherChat.job().getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.PROCESSING);
    }

    @Test
    void staleTerminalTargetCannotCancelNewActiveJob() throws Exception {
        Chat chat = saveChat(ME);
        Message oldMessage = saveMessage(chat.getId(), "old");
        Message oldAssistant = saveMessage(chat.getId(), MessageRole.ASSISTANT, "old answer");
        AiJob oldJob = AiJob.requested(
                chat.getId(), oldMessage.getId(), UUID.randomUUID(), NOW.plusMinutes(5), NOW);
        oldJob.markProcessing(NOW.plusSeconds(1));
        oldJob.complete(oldAssistant.getId(), NOW.plusSeconds(2));
        aiJobRepository.saveAndFlush(oldJob);

        Message newMessage = saveMessage(chat.getId(), "new");
        AiJob newJob = aiJobRepository.saveAndFlush(AiJob.requested(
                chat.getId(), newMessage.getId(), UUID.randomUUID(), NOW.plusMinutes(5), NOW));

        mockMvc.perform(post("/api/v1/chats/" + chat.getId()
                        + "/messages/" + oldMessage.getId() + "/cancel")
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isNoContent());

        assertThat(aiJobRepository.findById(oldJob.getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.COMPLETED);
        assertThat(aiJobRepository.findById(newJob.getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.REQUESTED);
        assertThat(aiJobEventRepository.findAll()).isEmpty();
    }

    @Test
    void missingAuthenticationIsRejected() throws Exception {
        Fixture fixture = fixture(ME, AiJobStatus.PROCESSING);

        mockMvc.perform(post("/api/v1/chats/" + fixture.chat().getId()
                        + "/messages/" + fixture.message().getId() + "/cancel"))
                .andExpect(status().isUnauthorized());

        assertThat(aiJobRepository.findById(fixture.job().getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.PROCESSING);
    }

    @Test
    void cancelledJobLeavesRoomForTheNextMessage() throws Exception {
        Fixture fixture = fixture(ME, AiJobStatus.PROCESSING);

        cancel(fixture, ME)
                .andExpect(status().isNoContent());

        mockMvc.perform(post("/api/v1/chats/" + fixture.chat().getId() + "/messages")
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME))
                        .contentType(org.springframework.http.MediaType.APPLICATION_JSON)
                        .content("{\"content\":\"next question\"}"))
                .andExpect(status().isAccepted());

        assertThat(aiJobRepository.findAll()).hasSize(2);
        assertThat(aiJobRepository.findAll().stream()
                .filter(job -> job.getStatus() == AiJobStatus.REQUESTED))
                .hasSize(1);
    }

    @Test
    void redisNotificationFailureDoesNotFailCancellation() throws Exception {
        Fixture fixture = fixture(ME, AiJobStatus.PROCESSING);
        doThrow(new IllegalStateException("redis unavailable"))
                .when(notificationPublisher).publish(org.mockito.ArgumentMatchers.any());

        cancel(fixture, ME)
                .andExpect(status().isNoContent());

        assertThat(aiJobRepository.findById(fixture.job().getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.CANCELLED);
        assertThat(aiJobEventRepository.findAll()).hasSize(1);
    }

    @Test
    void cancellationRollsBackJobAndEventWhenTransactionFails() throws Exception {
        Fixture fixture = fixture(ME, AiJobStatus.PROCESSING);
        doAnswer(invocation -> {
            invocation.callRealMethod();
            throw new IllegalStateException("forced transaction failure");
        }).when(cancellationExecutor).cancel(
                org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.eq(AiJobCancellationReason.USER_CANCELLED));

        cancel(fixture, ME)
                .andExpect(status().isInternalServerError());

        assertThat(aiJobRepository.findById(fixture.job().getAiJobId()).orElseThrow().getStatus())
                .isEqualTo(AiJobStatus.PROCESSING);
        assertThat(aiJobEventRepository.findAll()).isEmpty();
    }

    private org.springframework.test.web.servlet.ResultActions cancel(
            Fixture fixture,
            Long userId
    ) throws Exception {
        return mockMvc.perform(post("/api/v1/chats/" + fixture.chat().getId()
                        + "/messages/" + fixture.message().getId() + "/cancel")
                .header(HttpHeaders.AUTHORIZATION, bearer(userId)));
    }

    private Fixture fixture(Long userId, AiJobStatus status) {
        Chat chat = saveChat(userId);
        Message message = saveMessage(chat.getId(), "question");
        AiJob job = AiJob.requested(
                chat.getId(), message.getId(), UUID.randomUUID(), NOW.plusMinutes(5), NOW);
        if (status == AiJobStatus.PROCESSING) {
            job.markProcessing(NOW.plusSeconds(1));
        } else if (status == AiJobStatus.COMPLETED) {
            job.markProcessing(NOW.plusSeconds(1));
            Message assistant = saveMessage(chat.getId(), MessageRole.ASSISTANT, "answer");
            job.complete(assistant.getId(), NOW.plusSeconds(2));
        }
        job = aiJobRepository.saveAndFlush(job);
        return new Fixture(chat, message, job);
    }

    private Chat saveChat(Long userId) {
        return chatRepository.saveAndFlush(Chat.builder()
                .userId(userId)
                .title("test chat")
                .build());
    }

    private Message saveMessage(Long chatId, String content) {
        return saveMessage(chatId, MessageRole.USER, content);
    }

    private Message saveMessage(Long chatId, MessageRole role, String content) {
        return messageRepository.saveAndFlush(Message.builder()
                .chatId(chatId)
                .role(role)
                .content(content)
                .build());
    }

    private String bearer(Long userId) {
        return "Bearer " + jwtProvider.createAccessToken(userId, Role.USER);
    }

    private record Fixture(Chat chat, Message message, AiJob job) {
    }
}
