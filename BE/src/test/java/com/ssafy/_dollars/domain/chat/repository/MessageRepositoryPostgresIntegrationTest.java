package com.ssafy._dollars.domain.chat.repository;

import com.ssafy._dollars.domain.chat.entity.Message;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;

import java.time.LocalDateTime;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest
@ActiveProfiles("postgres-smoke")
@EnabledIfEnvironmentVariable(named = "TEST_POSTGRES_URL", matches = ".+")
class MessageRepositoryPostgresIntegrationTest {

    @Autowired private JdbcTemplate jdbc;
    @Autowired private MessageRepository repository;

    private Long userId;
    private Long chatId;

    @AfterEach
    void cleanup() {
        if (userId != null) {
            jdbc.update("delete from users where user_id = ?", userId);
        }
    }

    @Test
    void orderSystemInsertIsConditionalAndBusinessKeyIdempotent() {
        LocalDateTime now = LocalDateTime.now();
        jdbc.update("insert into users(provider, provider_user_id, user_name, role, created_at, updated_at, is_deleted) "
                + "values ('GOOGLE', 'notification-test-' || random(), 'notification', 'USER', ?, ?, false)", now, now);
        userId = jdbc.queryForObject("select max(user_id) from users", Long.class);
        jdbc.update("insert into chats(user_id, chat_title, created_at, updated_at, is_deleted) "
                + "values (?, 'notification', ?, ?, false)", userId, now, now);
        chatId = jdbc.queryForObject("select max(chat_id) from chats", Long.class);

        assertThat(repository.insertOrderSystemIfActive(
                chatId, userId, "주문이 접수되었습니다.", "ORDER:1:SUBMITTED", now)).isEqualTo(1);
        assertThat(repository.insertOrderSystemIfActive(
                chatId, userId, "주문이 접수되었습니다.", "ORDER:1:SUBMITTED", now)).isZero();
        assertThat(repository.findByBusinessKey("ORDER:1:SUBMITTED"))
                .map(Message::getSource)
                .hasValue(com.ssafy._dollars.domain.chat.entity.MessageSource.ORDER_SYSTEM);
    }
}
