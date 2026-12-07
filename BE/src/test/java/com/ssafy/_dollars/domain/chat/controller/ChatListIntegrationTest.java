package com.ssafy._dollars.domain.chat.controller;

import com.jayway.jsonpath.JsonPath;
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
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;

import java.util.ArrayList;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.nullValue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@ActiveProfiles("test")
@AutoConfigureMockMvc
class ChatListIntegrationTest {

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
    @DisplayName("커서로 끝까지 넘기면 내 방만 최신순으로 중복·누락 없이 받는다")
    void pagesThroughOwnChatsWithoutDuplicates() throws Exception {
        for (int i = 1; i <= 5; i++) {
            saveChat(ME, "내 방 " + i, false);
        }
        saveChat(OTHER, "남의 방", false);
        saveChat(ME, "삭제한 방", true);

        List<String> titles = new ArrayList<>();
        Long cursor = null;
        int requests = 0;

        do {
            String url = "/api/v1/chats?size=2" + (cursor == null ? "" : "&cursor=" + cursor);
            String body = mockMvc.perform(get(url).header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.success").value(true))
                    .andReturn()
                    .getResponse()
                    .getContentAsString();

            titles.addAll(JsonPath.read(body, "$.data.chats[*].chatTitle"));
            Number next = JsonPath.read(body, "$.data.nextCursor");
            cursor = next == null ? null : next.longValue();
            requests++;
        } while (cursor != null);

        assertThat(titles).containsExactly("내 방 5", "내 방 4", "내 방 3", "내 방 2", "내 방 1");
        assertThat(requests).isEqualTo(3);
    }

    @Test
    @DisplayName("size 를 보내지 않으면 20개씩 준다")
    void defaultSizeIsTwenty() throws Exception {
        for (int i = 1; i <= 25; i++) {
            saveChat(ME, "방 " + i, false);
        }

        mockMvc.perform(get("/api/v1/chats").header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.chats", hasSize(20)))
                .andExpect(jsonPath("$.data.hasNext").value(true));
    }

    @Test
    @DisplayName("방이 없으면 빈 목록과 hasNext=false 를 준다")
    void emptyList() throws Exception {
        mockMvc.perform(get("/api/v1/chats").header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.chats", hasSize(0)))
                .andExpect(jsonPath("$.data.hasNext").value(false))
                .andExpect(jsonPath("$.data.nextCursor").value(nullValue()));
    }

    @ParameterizedTest(name = "{0} -> 400")
    @ValueSource(strings = {"size=0", "size=51", "cursor=0", "cursor=-1", "size=abc", "cursor=abc"})
    @DisplayName("잘못된 cursor·size 는 400 INVALID_INPUT")
    void invalidParametersReturnBadRequest(String query) throws Exception {
        mockMvc.perform(get("/api/v1/chats?" + query).header(HttpHeaders.AUTHORIZATION, bearer(ME)))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.success").value(false))
                .andExpect(jsonPath("$.error.code").value("INVALID_INPUT"));
    }

    @Test
    @DisplayName("토큰이 없으면 401 UNAUTHORIZED")
    void missingTokenReturnsUnauthorized() throws Exception {
        mockMvc.perform(get("/api/v1/chats"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.error.code").value("UNAUTHORIZED"));
    }

    private String bearer(Long userId) {
        return "Bearer " + jwtProvider.createAccessToken(userId, Role.USER);
    }

    private void saveChat(Long userId, String title, boolean deleted) {
        Chat chat = Chat.builder()
                .userId(userId)
                .title(title)
                .build();
        ReflectionTestUtils.setField(chat, "deleted", deleted);
        chatRepository.save(chat);
    }
}
