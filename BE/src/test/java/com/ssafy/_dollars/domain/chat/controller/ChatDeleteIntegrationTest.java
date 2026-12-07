package com.ssafy._dollars.domain.chat.controller;

import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.user.entity.Role;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.HttpHeaders;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.hasSize;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@ActiveProfiles("test")
@AutoConfigureMockMvc
class ChatDeleteIntegrationTest {

    private static final Long ME = 1L;
    private static final Long OTHER = 2L;

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ChatRepository chatRepository;

    @Autowired
    private JwtProvider jwtProvider;

    @AfterEach
    void cleanUp() {
        chatRepository.deleteAll();
    }

    @Test
    @DisplayName("내 방을 삭제하면 204 를 주고 목록에서 사라진다")
    void deletesOwnChat() throws Exception {
        Chat target = saveChat(ME, "지울 방", false);
        saveChat(ME, "남길 방", false);

        mockMvc.perform(delete("/api/v1/chats/" + target.getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isNoContent());

        assertThat(chatRepository.findById(target.getId()).orElseThrow().isDeleted()).isTrue();

        mockMvc.perform(get("/api/v1/chats").header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.chats", hasSize(1)))
                .andExpect(jsonPath("$.data.chats[0].chatTitle").value("남길 방"));
    }

    @Test
    @DisplayName("남의 방은 404 를 주고 삭제되지 않는다")
    void cannotDeleteOtherUsersChat() throws Exception {
        Chat target = saveChat(OTHER, "남의 방", false);

        mockMvc.perform(delete("/api/v1/chats/" + target.getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.success").value(false))
                .andExpect(jsonPath("$.error.code").value("RESOURCE_NOT_FOUND"));

        assertThat(chatRepository.findById(target.getId()).orElseThrow().isDeleted()).isFalse();
    }

    @Test
    @DisplayName("없는 방은 404 RESOURCE_NOT_FOUND")
    void missingChatReturnsNotFound() throws Exception {
        mockMvc.perform(delete("/api/v1/chats/999999")
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.error.code").value("RESOURCE_NOT_FOUND"));
    }

    @Test
    @DisplayName("이미 삭제된 방을 다시 삭제하면 404 RESOURCE_NOT_FOUND")
    void alreadyDeletedChatReturnsNotFound() throws Exception {
        Chat target = saveChat(ME, "이미 지운 방", true);

        mockMvc.perform(delete("/api/v1/chats/" + target.getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.error.code").value("RESOURCE_NOT_FOUND"));
    }

    @Test
    @DisplayName("chatId 가 숫자가 아니면 400 INVALID_INPUT")
    void nonNumericChatIdReturnsBadRequest() throws Exception {
        mockMvc.perform(delete("/api/v1/chats/abc")
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("INVALID_INPUT"));
    }

    @Test
    @DisplayName("토큰이 없으면 401 UNAUTHORIZED")
    void missingTokenReturnsUnauthorized() throws Exception {
        Chat target = saveChat(ME, "지울 방", false);

        mockMvc.perform(delete("/api/v1/chats/" + target.getId()))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.error.code").value("UNAUTHORIZED"));

        assertThat(chatRepository.findById(target.getId()).orElseThrow().isDeleted()).isFalse();
    }

    private String bearer(Long userId) {
        return "Bearer " + jwtProvider.createAccessToken(userId, Role.USER);
    }

    private Chat saveChat(Long userId, String title, boolean deleted) {
        Chat chat = Chat.builder()
                .userId(userId)
                .title(title)
                .build();
        ReflectionTestUtils.setField(chat, "deleted", deleted);
        return chatRepository.save(chat);
    }
}
