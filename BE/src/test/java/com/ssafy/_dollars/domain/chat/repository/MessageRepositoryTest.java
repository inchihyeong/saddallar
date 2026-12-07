package com.ssafy._dollars.domain.chat.repository;

import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.entity.MessageSource;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.data.jpa.test.autoconfigure.DataJpaTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Slice;
import org.springframework.data.jpa.repository.config.EnableJpaAuditing;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

@DataJpaTest
@ActiveProfiles("test")
class MessageRepositoryTest {

    private static final Long CHAT = 1L;
    private static final Long OTHER_CHAT = 2L;

    @TestConfiguration
    @EnableJpaAuditing
    static class AuditingConfig {
    }

    @Autowired
    private MessageRepository messageRepository;

    @Test
    @DisplayName("해당 채팅방의 삭제되지 않은 메시지만 최신순으로 조회한다")
    void returnsOnlyActiveMessagesOfChatNewestFirst() {
        save(CHAT, MessageRole.USER, "첫 질문", false);
        save(CHAT, MessageRole.ASSISTANT, "첫 답변", false);
        save(OTHER_CHAT, MessageRole.USER, "다른 방 메시지", false);
        save(CHAT, MessageRole.USER, "삭제된 메시지", true);
        save(CHAT, MessageRole.USER, "두 번째 질문", false);

        Slice<Message> slice = messageRepository.findByChatIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                CHAT, Long.MAX_VALUE, PageRequest.of(0, 10)
        );

        assertThat(slice.getContent()).extracting(Message::getContent)
                .containsExactly("두 번째 질문", "첫 답변", "첫 질문");
        assertThat(slice.hasNext()).isFalse();
    }

    @Test
    @DisplayName("커서보다 작은 번호의 메시지만 조회한다")
    void returnsOnlyMessagesOlderThanCursor() {
        save(CHAT, MessageRole.USER, "1", false);
        save(CHAT, MessageRole.USER, "2", false);
        Message third = save(CHAT, MessageRole.USER, "3", false);
        save(CHAT, MessageRole.USER, "4", false);

        Slice<Message> slice = messageRepository.findByChatIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                CHAT, third.getId(), PageRequest.of(0, 10)
        );

        assertThat(slice.getContent()).extracting(Message::getContent).containsExactly("2", "1");
    }

    @Test
    @DisplayName("size 보다 메시지가 많으면 size 개만 주고 hasNext=true 이다")
    void hasNextWhenMoreMessagesThanSize() {
        save(CHAT, MessageRole.USER, "1", false);
        save(CHAT, MessageRole.USER, "2", false);
        save(CHAT, MessageRole.USER, "3", false);

        Slice<Message> slice = messageRepository.findByChatIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                CHAT, Long.MAX_VALUE, PageRequest.of(0, 2)
        );

        assertThat(slice.getContent()).extracting(Message::getContent).containsExactly("3", "2");
        assertThat(slice.hasNext()).isTrue();
    }

    @Test
    @DisplayName("role 은 문자열로 저장되고 긴 내용도 잘리지 않는다")
    void storesRoleAsStringAndKeepsLongContent() {
        String longContent = "가".repeat(5000);
        Message saved = save(CHAT, MessageRole.ASSISTANT, longContent, false);

        Message reloaded = messageRepository.findById(saved.getId()).orElseThrow();

        assertThat(reloaded.getRole()).isEqualTo(MessageRole.ASSISTANT);
        assertThat(reloaded.getContent()).hasSize(5000);
        assertThat(reloaded.getCreatedAt()).isNotNull();
    }

    @Test
    @DisplayName("AI context 조회는 ORDER_SYSTEM을 DB에서 제외한 뒤 limit을 적용한다")
    void excludesOrderSystemBeforeApplyingContextLimit() {
        save(CHAT, MessageRole.USER, "legacy-null-1", false);
        save(CHAT, MessageRole.ASSISTANT, "legacy-null-2", false);
        save(CHAT, MessageRole.ASSISTANT, "system-1", false, MessageSource.ORDER_SYSTEM);
        save(CHAT, MessageRole.ASSISTANT, "system-2", false, MessageSource.ORDER_SYSTEM);
        save(CHAT, MessageRole.USER, "user-3", false);
        Message current = save(CHAT, MessageRole.ASSISTANT, "current", false);

        List<Message> context = messageRepository.findRecentForContext(
                CHAT, current.getId(), PageRequest.of(0, 3));

        assertThat(context).extracting(Message::getContent)
                .containsExactly("user-3", "legacy-null-2", "legacy-null-1");
    }

    private Message save(Long chatId, MessageRole role, String content, boolean deleted) {
        return save(chatId, role, content, deleted, null);
    }

    private Message save(Long chatId, MessageRole role, String content, boolean deleted, MessageSource source) {
        Message message = Message.builder()
                .chatId(chatId)
                .role(role)
                .content(content)
                .source(source)
                .build();
        ReflectionTestUtils.setField(message, "deleted", deleted);
        return messageRepository.saveAndFlush(message);
    }
}
