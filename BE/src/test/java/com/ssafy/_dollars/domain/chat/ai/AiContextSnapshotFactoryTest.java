package com.ssafy._dollars.domain.chat.ai;

import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.domain.Pageable;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.verify;
import static org.mockito.BDDMockito.given;

@ExtendWith(MockitoExtension.class)
class AiContextSnapshotFactoryTest {

    @Mock
    private MessageRepository messageRepository;

    @Test
    void buildsBoundedChronologicalContextAndSeparatesCurrentMessage() {
        Message current = message(20L, MessageRole.USER, "현재");
        Message newest = message(19L, MessageRole.ASSISTANT, "최신 이전");
        Message oldest = message(18L, MessageRole.USER, "가장 오래된 이전");
        given(messageRepository.findRecentForContext(eq(10L), eq(20L), org.mockito.ArgumentMatchers.any(Pageable.class)))
                .willReturn(List.of(newest, oldest));

        AiContextSnapshot snapshot = new AiContextSnapshotFactory(messageRepository).create(10L, current);

        assertThat(snapshot.summary()).isNull();
        assertThat(snapshot.recentMessages())
                .extracting(AiContextMessage::messageId)
                .containsExactly(18L, 19L);
        assertThat(snapshot.recentMessages())
                .extracting(AiContextMessage::content)
                .containsExactly("가장 오래된 이전", "최신 이전");
        assertThat(snapshot.currentMessage().messageId()).isEqualTo(20L);
        assertThat(snapshot.currentMessage().content()).isEqualTo("현재");
        verify(messageRepository).findRecentForContext(eq(10L), eq(20L), org.mockito.ArgumentMatchers.any(Pageable.class));
    }

    @Test
    void usesMessageCountBoundForRecentContext() {
        Message current = message(100L, MessageRole.USER, "현재");
        given(messageRepository.findRecentForContext(eq(10L), eq(100L), org.mockito.ArgumentMatchers.any(Pageable.class)))
                .willReturn(List.of());

        new AiContextSnapshotFactory(messageRepository).create(10L, current);

        org.mockito.ArgumentCaptor<Pageable> pageable = org.mockito.ArgumentCaptor.forClass(Pageable.class);
        verify(messageRepository).findRecentForContext(eq(10L), eq(100L), pageable.capture());
        assertThat(pageable.getValue().getPageSize())
                .isEqualTo(AiContextSnapshotFactory.RECENT_CONTEXT_MESSAGE_LIMIT);
    }

    private static Message message(Long id, MessageRole role, String content) {
        Message message = Message.builder().chatId(10L).role(role).content(content).build();
        ReflectionTestUtils.setField(message, "id", id);
        return message;
    }
}
