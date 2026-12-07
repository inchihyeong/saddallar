package com.ssafy._dollars.domain.chat.controller;

import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.user.entity.Role;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@ActiveProfiles("test")
@AutoConfigureMockMvc
class ChatTitleUpdateIntegrationTest {

    private static final Long ME = 1L;
    private static final Long OTHER = 2L;
    private static final String ORIGINAL_TITLE = "원래 제목";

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
    @DisplayName("내 방 제목을 바꾸면 앞뒤 공백을 제거해 저장하고 200 과 바뀐 방 정보를 준다")
    void updatesOwnChatTitle() throws Exception {
        Chat chat = saveChat(ME, false);

        mockMvc.perform(patch("/api/v1/chats/" + chat.getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"chatTitle\":\"  삼성전자 분석 모음  \"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data.chatId").value(chat.getId()))
                .andExpect(jsonPath("$.data.chatTitle").value("삼성전자 분석 모음"))
                .andExpect(jsonPath("$.data.createdAt").exists());

        assertThat(reloadTitle(chat)).isEqualTo("삼성전자 분석 모음");

        mockMvc.perform(get("/api/v1/chats").header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.chats[0].chatTitle").value("삼성전자 분석 모음"));
    }

    @Test
    @DisplayName("50자는 저장되고 51자는 400 INVALID_INPUT 이다")
    void enforcesFiftyCharacterLimit() throws Exception {
        Chat chat = saveChat(ME, false);
        String url = "/api/v1/chats/" + chat.getId();

        mockMvc.perform(patch(url)
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"chatTitle\":\"" + "가".repeat(51) + "\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("INVALID_INPUT"));
        assertThat(reloadTitle(chat)).isEqualTo(ORIGINAL_TITLE);

        mockMvc.perform(patch(url)
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"chatTitle\":\"" + "가".repeat(50) + "\"}"))
                .andExpect(status().isOk());
        assertThat(reloadTitle(chat)).isEqualTo("가".repeat(50));
    }

    @Test
    @DisplayName("남의 방 제목은 바꿀 수 없고 404 를 주며 제목이 그대로다")
    void cannotUpdateOtherUsersChat() throws Exception {
        Chat others = saveChat(OTHER, false);

        mockMvc.perform(patch("/api/v1/chats/" + others.getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"chatTitle\":\"탈취한 제목\"}"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.error.code").value("RESOURCE_NOT_FOUND"));

        assertThat(reloadTitle(others)).isEqualTo(ORIGINAL_TITLE);
    }

    @Test
    @DisplayName("삭제된 방이나 없는 방은 404 이고 삭제된 방은 되살아나지 않는다")
    void cannotUpdateDeletedOrMissingChat() throws Exception {
        Chat deleted = saveChat(ME, true);

        mockMvc.perform(patch("/api/v1/chats/" + deleted.getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"chatTitle\":\"새 제목\"}"))
                .andExpect(status().isNotFound());

        Chat reloaded = chatRepository.findById(deleted.getId()).orElseThrow();
        assertThat(reloaded.isDeleted()).isTrue();
        assertThat(reloaded.getTitle()).isEqualTo(ORIGINAL_TITLE);

        mockMvc.perform(patch("/api/v1/chats/999999")
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"chatTitle\":\"새 제목\"}"))
                .andExpect(status().isNotFound());
    }

    @ParameterizedTest(name = "{0} -> 400")
    @ValueSource(strings = {"{\"chatTitle\":\"\"}", "{\"chatTitle\":\"   \"}", "{}", "{\"chatTitle\":null}"})
    @DisplayName("비어 있거나 공백뿐인 제목은 400 INVALID_INPUT")
    void rejectsBlankTitle(String body) throws Exception {
        Chat chat = saveChat(ME, false);

        mockMvc.perform(patch("/api/v1/chats/" + chat.getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("INVALID_INPUT"));

        assertThat(reloadTitle(chat)).isEqualTo(ORIGINAL_TITLE);
    }

    @ParameterizedTest(name = "본문 [{0}] -> 400")
    @ValueSource(strings = {"", "{\"chatTitle\":\"깨진", "not-json"})
    @DisplayName("본문이 없거나 JSON 이 깨지면 500 이 아니라 400 INVALID_INPUT")
    void rejectsMalformedBody(String body) throws Exception {
        Chat chat = saveChat(ME, false);

        mockMvc.perform(patch("/api/v1/chats/" + chat.getId())
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("INVALID_INPUT"));
    }

    @Test
    @DisplayName("토큰이 없으면 401 이고 chatId 가 숫자가 아니면 400 이다")
    void rejectsUnauthenticatedAndInvalidPath() throws Exception {
        Chat chat = saveChat(ME, false);

        mockMvc.perform(patch("/api/v1/chats/" + chat.getId())
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"chatTitle\":\"새 제목\"}"))
                .andExpect(status().isUnauthorized());

        mockMvc.perform(patch("/api/v1/chats/abc")
                        .header(HttpHeaders.AUTHORIZATION, bearer(ME))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"chatTitle\":\"새 제목\"}"))
                .andExpect(status().isBadRequest());

        assertThat(reloadTitle(chat)).isEqualTo(ORIGINAL_TITLE);
    }

    private String bearer(Long userId) {
        return "Bearer " + jwtProvider.createAccessToken(userId, Role.USER);
    }

    private Chat saveChat(Long userId, boolean deleted) {
        Chat chat = Chat.builder()
                .userId(userId)
                .title(ORIGINAL_TITLE)
                .build();
        ReflectionTestUtils.setField(chat, "deleted", deleted);
        return chatRepository.save(chat);
    }

    private String reloadTitle(Chat chat) {
        return chatRepository.findById(chat.getId()).orElseThrow().getTitle();
    }
}
