package com.ssafy._dollars.global.config;

import com.ssafy._dollars.domain.chat.dto.response.MessageResponse;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;
import tools.jackson.databind.json.JsonMapper;

import java.time.Clock;
import java.time.LocalDateTime;
import java.time.ZoneOffset;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest
@ActiveProfiles("test")
class JsonTimeConfigTest {

    @Autowired
    private JsonMapper objectMapper;

    @Autowired
    private Clock clock;

    @Test
    @DisplayName("서버는 UTC 시계를 쓴다")
    void usesUtcClock() {
        assertThat(clock.getZone()).isEqualTo(ZoneOffset.UTC);
    }

    @Test
    @DisplayName("응답의 시각에는 UTC 오프셋이 붙는다")
    void writesTimestampWithUtcOffset() {
        MessageResponse response = new MessageResponse(
                1L,
                10L,
                MessageRole.ASSISTANT,
                "안녕하세요",
                LocalDateTime.of(2026, 9, 21, 1, 13, 34),
                null
        );

        String json = objectMapper.writeValueAsString(response);

        assertThat(json).contains("\"createdAt\":\"2026-09-21T01:13:34Z\"");
    }

    @Test
    @DisplayName("시간대 표기가 있으면 화면은 그 지역 시각으로 읽는다")
    void offsetLetsClientsConvert() {
        String json = objectMapper.writeValueAsString(LocalDateTime.of(2026, 9, 21, 1, 13, 34));

        assertThat(json).isEqualTo("\"2026-09-21T01:13:34Z\"");
    }
}
