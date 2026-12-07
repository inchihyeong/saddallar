package com.ssafy._dollars.domain.chat.service;

import com.ssafy._dollars.domain.chat.dto.response.MessageResponse;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import com.ssafy._dollars.domain.notification.service.SseEmitterRegistry;
import com.ssafy._dollars.domain.order.service.OrderApprovalService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.InvalidDataAccessResourceUsageException;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.CannotCreateTransactionException;

import java.time.Clock;
import java.time.LocalDateTime;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

@ExtendWith(MockitoExtension.class)
class AiReplyServiceTest {

    private static final Long USER_ID = 1L;
    private static final Long CHAT_ID = 10L;
    private static final Long MESSAGE_ID = 100L;
    private static final String THREAD_ID = "6a2f0f1e-0f0c-4f3a-9f0c-1a2b3c4d5e6f";
    private static final String CONTENT = "삼성전자 최근 흐름을 정리했어요.";

    @Mock
    ChatRepository chatRepository;

    @Mock
    MessageRepository messageRepository;

    @Mock
    SseEmitterRegistry sseEmitterRegistry;

    @Mock
    OrderApprovalService orderApprovalService;

    private AiReplyService aiReplyService;

    @BeforeEach
    void setUp() {
        aiReplyService = new AiReplyService(
                chatRepository,
                messageRepository,
                sseEmitterRegistry,
                orderApprovalService,
                Clock.systemUTC()
        );
    }

    @Test
    @DisplayName("AI 답변을 ASSISTANT 메시지로 저장하고 SSE 로 전달한다")
    void storesAssistantMessageAndSendsEvent() {
        given(chatRepository.existsByIdAndUserIdAndDeletedFalse(CHAT_ID, USER_ID)).willReturn(true);
        given(messageRepository.saveAndFlush(any(Message.class))).willAnswer(invocation -> stored(invocation.getArgument(0)));
        given(sseEmitterRegistry.send(eq(USER_ID), eq(AiReplyService.REPLY_EVENT), any())).willReturn(true);

        MessageResponse response = aiReplyService.handleReply(USER_ID, CHAT_ID, THREAD_ID, CONTENT);

        ArgumentCaptor<Message> saved = ArgumentCaptor.forClass(Message.class);
        verify(messageRepository).saveAndFlush(saved.capture());
        assertThat(saved.getValue().getChatId()).isEqualTo(CHAT_ID);
        assertThat(saved.getValue().getRole()).isEqualTo(MessageRole.ASSISTANT);
        assertThat(saved.getValue().getContent()).isEqualTo(CONTENT);

        ArgumentCaptor<Object> event = ArgumentCaptor.forClass(Object.class);
        verify(sseEmitterRegistry).send(eq(USER_ID), eq(AiReplyService.REPLY_EVENT), event.capture());
        assertThat(event.getValue()).isEqualTo(response);

        assertThat(response.messageId()).isEqualTo(MESSAGE_ID);
        assertThat(response.chatId()).isEqualTo(CHAT_ID);
        assertThat(response.role()).isEqualTo(MessageRole.ASSISTANT);
        assertThat(response.content()).isEqualTo(CONTENT);
    }

    @Test
    @DisplayName("전달이 실패해도 저장은 유지하고 응답을 반환한다")
    void keepsStoredMessageWhenDeliveryFails() {
        given(chatRepository.existsByIdAndUserIdAndDeletedFalse(CHAT_ID, USER_ID)).willReturn(true);
        given(messageRepository.saveAndFlush(any(Message.class))).willAnswer(invocation -> stored(invocation.getArgument(0)));
        given(sseEmitterRegistry.send(eq(USER_ID), eq(AiReplyService.REPLY_EVENT), any())).willReturn(false);

        MessageResponse response = aiReplyService.handleReply(USER_ID, CHAT_ID, THREAD_ID, CONTENT);

        assertThat(response.messageId()).isEqualTo(MESSAGE_ID);
        verify(messageRepository).saveAndFlush(any(Message.class));
    }

    @Test
    @DisplayName("스레드 아이디가 비어 있으면 결속을 시도하지 않는다")
    void skipsThreadBindingWhenThreadIdIsMissing() {
        given(chatRepository.existsByIdAndUserIdAndDeletedFalse(CHAT_ID, USER_ID)).willReturn(true);
        given(messageRepository.saveAndFlush(any(Message.class))).willAnswer(invocation -> stored(invocation.getArgument(0)));

        aiReplyService.handleReply(USER_ID, CHAT_ID, "  ", CONTENT);

        verify(chatRepository, never()).bindThreadId(anyLong(), anyString(), any(LocalDateTime.class));
    }

    @Test
    @DisplayName("스레드 아이디는 비어 있을 때만 채운다")
    void bindsThreadIdOnlyWhenAbsent() {
        given(chatRepository.existsByIdAndUserIdAndDeletedFalse(CHAT_ID, USER_ID)).willReturn(true);
        given(messageRepository.saveAndFlush(any(Message.class))).willAnswer(invocation -> stored(invocation.getArgument(0)));
        given(chatRepository.bindThreadId(eq(CHAT_ID), eq(THREAD_ID), any(LocalDateTime.class))).willReturn(0);

        MessageResponse response = aiReplyService.handleReply(USER_ID, CHAT_ID, THREAD_ID, CONTENT);

        verify(chatRepository).bindThreadId(eq(CHAT_ID), eq(THREAD_ID), any(LocalDateTime.class));
        assertThat(response.messageId()).isEqualTo(MESSAGE_ID);
    }

    @Test
    @DisplayName("없거나 남의 채팅방이면 저장하지 않고 404 로 막는다")
    void rejectsChatThatIsMissingOrNotOwned() {
        given(chatRepository.existsByIdAndUserIdAndDeletedFalse(CHAT_ID, USER_ID)).willReturn(false);

        assertThatThrownBy(() -> aiReplyService.handleReply(USER_ID, CHAT_ID, THREAD_ID, CONTENT))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.RESOURCE_NOT_FOUND);

        verify(messageRepository, never()).saveAndFlush(any(Message.class));
        verify(sseEmitterRegistry, never()).send(anyLong(), anyString(), any());
    }

    @Test
    @DisplayName("데이터베이스에 연결할 수 없으면 503 으로 알린다")
    void mapsDatabaseOutageToServiceUnavailable() {
        given(chatRepository.existsByIdAndUserIdAndDeletedFalse(CHAT_ID, USER_ID))
                .willThrow(new CannotCreateTransactionException("db down"));

        assertThatThrownBy(() -> aiReplyService.handleReply(USER_ID, CHAT_ID, THREAD_ID, CONTENT))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.SERVICE_UNAVAILABLE);
    }

    @Test
    @DisplayName("저장 중 데이터베이스 오류가 나면 500 으로 알린다")
    void mapsDatabaseErrorToInternalError() {
        given(chatRepository.existsByIdAndUserIdAndDeletedFalse(CHAT_ID, USER_ID)).willReturn(true);
        given(messageRepository.saveAndFlush(any(Message.class)))
                .willThrow(new InvalidDataAccessResourceUsageException("bad sql"));

        assertThatThrownBy(() -> aiReplyService.handleReply(USER_ID, CHAT_ID, THREAD_ID, CONTENT))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.INTERNAL_ERROR);

        verify(sseEmitterRegistry, never()).send(anyLong(), anyString(), any());
    }

    private Message stored(Message message) {
        ReflectionTestUtils.setField(message, "id", MESSAGE_ID);
        ReflectionTestUtils.setField(message, "createdAt", LocalDateTime.now());
        return message;
    }
}
