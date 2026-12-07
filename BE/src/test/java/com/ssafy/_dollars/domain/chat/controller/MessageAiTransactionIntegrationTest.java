package com.ssafy._dollars.domain.chat.controller;

import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.chat.ai.AiResponseRequestedEventFactory;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import com.ssafy._dollars.domain.chat.repository.OutboxEventRepository;
import com.ssafy._dollars.domain.user.entity.Role;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.BDDMockito.willThrow;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@ActiveProfiles("test")
@AutoConfigureMockMvc
class MessageAiTransactionIntegrationTest {

    private static final Long USER_ID = 31L;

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
    private OutboxEventRepository outboxEventRepository;

    @MockitoBean
    private AiResponseRequestedEventFactory aiResponseRequestedEventFactory;

    @AfterEach
    void cleanUp() {
        outboxEventRepository.deleteAll();
        aiJobRepository.deleteAll();
        messageRepository.deleteAll();
        chatRepository.deleteAll();
    }

    @Test
    void outboxCreationFailureRollsBackMessageAndJob() throws Exception {
        Chat chat = chatRepository.save(Chat.builder().userId(USER_ID).title("테스트 방").build());
        willThrow(new BusinessException(ErrorCode.AI_CONTEXT_TOO_LARGE))
                .given(aiResponseRequestedEventFactory)
                .create(any(), any(), any(), any(), any(), any(), any());

        mockMvc.perform(post("/api/v1/chats/" + chat.getId() + "/messages")
                        .header(HttpHeaders.AUTHORIZATION,
                                "Bearer " + jwtProvider.createAccessToken(USER_ID, Role.USER))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"content\":\"롤백되어야 합니다\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("AI_CONTEXT_TOO_LARGE"));

        assertThat(messageRepository.findAll()).isEmpty();
        assertThat(aiJobRepository.findAll()).isEmpty();
        assertThat(outboxEventRepository.findAll()).isEmpty();
    }
}
