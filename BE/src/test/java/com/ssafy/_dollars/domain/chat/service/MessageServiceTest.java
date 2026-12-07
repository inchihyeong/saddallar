package com.ssafy._dollars.domain.chat.service;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.ssafy._dollars.domain.chat.dto.response.MessagePageResponse;
import com.ssafy._dollars.domain.chat.dto.response.MessageResponse;
import com.ssafy._dollars.domain.chat.ai.AiContextSnapshot;
import com.ssafy._dollars.domain.chat.ai.AiContextSnapshotFactory;
import com.ssafy._dollars.domain.chat.ai.AiResponseRequestedEventFactory;
import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.entity.MessageRole;
import com.ssafy._dollars.domain.chat.entity.OutboxEvent;
import com.ssafy._dollars.domain.chat.repository.AiJobRepository;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import com.ssafy._dollars.domain.chat.repository.OutboxEventRepository;
import com.ssafy._dollars.domain.order.service.OrderApprovalService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.slf4j.LoggerFactory;
import org.springframework.dao.InvalidDataAccessResourceUsageException;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.SliceImpl;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.CannotCreateTransactionException;

import java.time.Clock;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.stream.Collectors;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.verify;

@ExtendWith(MockitoExtension.class)
class MessageServiceTest {

    private static final Long USER_ID = 1L;
    private static final Long CHAT_ID = 10L;
    private static final String CONTENT = "내 계좌 123-456 으로 삼성전자 5주 매수해줘";
    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 18, 4, 30);

    @Mock
    ChatRepository chatRepository;

    @Mock
    MessageRepository messageRepository;

    @Mock
    AiJobRepository aiJobRepository;

    @Mock
    OutboxEventRepository outboxEventRepository;

    @Mock
    AiContextSnapshotFactory aiContextSnapshotFactory;

    @Mock
    AiResponseRequestedEventFactory aiResponseRequestedEventFactory;

    @Mock
    OrderApprovalService orderApprovalService;

    private MessageService messageService;
    private final Logger logger = (Logger) LoggerFactory.getLogger(MessageService.class);
    private ListAppender<ILoggingEvent> appender;

    @BeforeEach
    void setUp() {
        messageService = new MessageService(
                chatRepository,
                messageRepository,
                aiJobRepository,
                outboxEventRepository,
                aiContextSnapshotFactory,
                aiResponseRequestedEventFactory,
                Clock.fixed(NOW.toInstant(ZoneOffset.UTC), ZoneOffset.UTC),
                orderApprovalService
        );
        lenient()
                .when(orderApprovalService.findByMessageIds(any()))
                .thenReturn(Map.of());
        appender = new ListAppender<>();
        appender.start();
        logger.addAppender(appender);
    }

    @AfterEach
    void tearDown() {
        logger.detachAppender(appender);
        appender.stop();
    }

    @Test
    @DisplayName("내 방이면 사용자 메시지로 저장하고 저장된 메시지를 돌려준다")
    void savesUserMessage() {
        givenChatOwned(true);
        givenSavedWithId(100L);

        MessageResponse response = messageService.send(USER_ID, CHAT_ID, CONTENT);

        ArgumentCaptor<Message> captor = ArgumentCaptor.forClass(Message.class);
        verify(messageRepository).save(captor.capture());
        assertThat(captor.getValue().getChatId()).isEqualTo(CHAT_ID);
        assertThat(captor.getValue().getRole()).isEqualTo(MessageRole.USER);
        assertThat(captor.getValue().getContent()).isEqualTo(CONTENT);

        assertThat(response.messageId()).isEqualTo(100L);
        assertThat(response.chatId()).isEqualTo(CHAT_ID);
        assertThat(response.role()).isEqualTo(MessageRole.USER);
        verify(chatRepository, never()).existsByIdAndUserIdAndDeletedFalse(CHAT_ID, USER_ID);
        verify(aiJobRepository).findActiveByChatIdForUpdate(CHAT_ID);
        verify(outboxEventRepository).save(any(OutboxEvent.class));
    }

    @Test
    @DisplayName("전송 완료 로그에는 길이만 남기고 메시지 내용은 남기지 않는다")
    void logsCompletedEventWithoutContent() {
        givenChatOwned(true);
        givenSavedWithId(100L);

        messageService.send(USER_ID, CHAT_ID, CONTENT);

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.INFO);
        assertThat(keyValues(event))
                .containsEntry("event", "message_send_completed")
                .containsEntry("chatId", "10")
                .containsEntry("messageId", "100")
                .containsEntry("contentLength", String.valueOf(CONTENT.length()));
        assertThat(loggedText(event)).doesNotContain(CONTENT).doesNotContain("123-456");
    }

    @Test
    @DisplayName("없거나 남의 방이면 저장하지 않고 RESOURCE_NOT_FOUND 와 WARN 로그를 남긴다")
    void rejectsMissingOrForeignChat() {
        givenChatOwned(false);

        assertThatThrownBy(() -> messageService.send(USER_ID, CHAT_ID, CONTENT))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.RESOURCE_NOT_FOUND)
                );

        verify(messageRepository, never()).save(any(Message.class));
        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.WARN);
        assertThat(keyValues(event))
                .containsEntry("event", "message_send_failed")
                .containsEntry("reason", "CHAT_NOT_FOUND")
                .containsEntry("chatId", "10");
    }

    @Test
    @DisplayName("방 확인 중 DB 연결 실패면 SERVICE_UNAVAILABLE 로 바꾸고 ERROR 로그를 남긴다")
    void mapsOwnershipCheckFailureToServiceUnavailable() {
        given(chatRepository.findOwnedActiveByIdForUpdate(CHAT_ID, USER_ID))
                .willThrow(new CannotCreateTransactionException("could not open connection"));

        assertThatThrownBy(() -> messageService.send(USER_ID, CHAT_ID, CONTENT))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.SERVICE_UNAVAILABLE)
                );

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.ERROR);
        assertThat(keyValues(event))
                .containsEntry("event", "message_send_failed")
                .containsEntry("reason", "DATABASE_UNAVAILABLE")
                .containsEntry("exception_type", "CannotCreateTransactionException");
        assertThat(event.getThrowableProxy()).isNotNull();
    }

    @Test
    @DisplayName("저장 중 그 밖의 DB 오류면 INTERNAL_ERROR 로 바꾸고 ERROR 로그를 남긴다")
    void mapsSaveFailureToInternalError() {
        givenChatOwned(true);
        given(messageRepository.save(any(Message.class)))
                .willThrow(new InvalidDataAccessResourceUsageException("bad grammar"));

        assertThatThrownBy(() -> messageService.send(USER_ID, CHAT_ID, CONTENT))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.INTERNAL_ERROR)
                );

        assertThat(keyValues(singleEvent()))
                .containsEntry("event", "message_send_failed")
                .containsEntry("reason", "DATABASE_ERROR");
    }

    @Test
    @DisplayName("조회 결과는 오래된 순으로 뒤집고 nextCursor 는 페이지에서 가장 오래된 메시지 번호다")
    void returnsOldestFirstWithCursorAtOldest() {
        givenChatOwned(true);
        given(messageRepository.findByChatIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                eq(CHAT_ID), eq(Long.MAX_VALUE), any(Pageable.class)
        )).willReturn(new SliceImpl<>(
                List.of(message(9L, "9"), message(8L, "8"), message(7L, "7")),
                PageRequest.of(0, 3),
                true
        ));

        MessagePageResponse page = messageService.getMessages(USER_ID, CHAT_ID, null, 3);

        assertThat(page.messages()).extracting(MessageResponse::messageId).containsExactly(7L, 8L, 9L);
        assertThat(page.nextCursor()).isEqualTo(7L);
        assertThat(page.hasNext()).isTrue();
    }

    @Test
    @DisplayName("커서가 있으면 그 번호보다 작은 메시지를 조회하고 마지막 페이지면 nextCursor 는 null 이다")
    void lastPageHasNoNextCursor() {
        givenChatOwned(true);
        given(messageRepository.findByChatIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                eq(CHAT_ID), eq(7L), any(Pageable.class)
        )).willReturn(new SliceImpl<>(
                List.of(message(6L, "6"), message(5L, "5")),
                PageRequest.of(0, 3),
                false
        ));

        MessagePageResponse page = messageService.getMessages(USER_ID, CHAT_ID, 7L, 3);

        assertThat(page.messages()).extracting(MessageResponse::messageId).containsExactly(5L, 6L);
        assertThat(page.nextCursor()).isNull();
        assertThat(page.hasNext()).isFalse();
    }

    @Test
    @DisplayName("남의 방 대화는 조회하지 않고 RESOURCE_NOT_FOUND 와 message_list_failed 로그를 남긴다")
    void rejectsListingForeignChat() {
        givenChatOwned(false);

        assertThatThrownBy(() -> messageService.getMessages(USER_ID, CHAT_ID, null, 20))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.RESOURCE_NOT_FOUND)
                );

        verify(messageRepository, never())
                .findByChatIdAndDeletedFalseAndIdLessThanOrderByIdDesc(anyLong(), anyLong(), any(Pageable.class));
        assertThat(keyValues(singleEvent()))
                .containsEntry("event", "message_list_failed")
                .containsEntry("reason", "CHAT_NOT_FOUND");
    }

    @Test
    @DisplayName("조회 중 DB 연결 실패면 SERVICE_UNAVAILABLE 로 바꾸고 message_list_failed 로그를 남긴다")
    void mapsListFailureToServiceUnavailable() {
        givenChatOwned(true);
        given(messageRepository.findByChatIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                eq(CHAT_ID), anyLong(), any(Pageable.class)
        )).willThrow(new CannotCreateTransactionException("could not open connection"));

        assertThatThrownBy(() -> messageService.getMessages(USER_ID, CHAT_ID, null, 20))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.SERVICE_UNAVAILABLE)
                );

        assertThat(keyValues(singleEvent()))
                .containsEntry("event", "message_list_failed")
                .containsEntry("reason", "DATABASE_UNAVAILABLE");
    }

    private void givenChatOwned(boolean owned) {
        lenient().when(chatRepository.existsByIdAndUserIdAndDeletedFalse(CHAT_ID, USER_ID)).thenReturn(owned);
        if (owned) {
            Chat chat = Chat.builder().userId(USER_ID).title("test").build();
            ReflectionTestUtils.setField(chat, "id", CHAT_ID);
            lenient().when(chatRepository.findOwnedActiveByIdForUpdate(CHAT_ID, USER_ID))
                    .thenReturn(Optional.of(chat));
        } else {
            lenient().when(chatRepository.findOwnedActiveByIdForUpdate(CHAT_ID, USER_ID))
                    .thenReturn(Optional.empty());
        }
    }

    private void givenSavedWithId(Long messageId) {
        given(aiJobRepository.findActiveByChatIdForUpdate(CHAT_ID)).willReturn(Optional.empty());
        given(aiContextSnapshotFactory.create(eq(CHAT_ID), any(Message.class)))
                .willReturn(new AiContextSnapshot(
                        null,
                        List.of(),
                        new com.ssafy._dollars.domain.chat.ai.AiContextMessage(
                                messageId,
                                MessageRole.USER.name(),
                                CONTENT
                        )
                ));
        given(messageRepository.save(any(Message.class))).willAnswer(invocation -> {
            Message message = invocation.getArgument(0);
            ReflectionTestUtils.setField(message, "id", messageId);
            return message;
        });
        given(aiJobRepository.save(any(AiJob.class))).willAnswer(invocation -> {
            AiJob job = invocation.getArgument(0);
            ReflectionTestUtils.setField(job, "aiJobId", 200L);
            return job;
        });
        given(aiResponseRequestedEventFactory.create(
                any(), any(AiJob.class), eq(USER_ID), any(Message.class),
                any(AiContextSnapshot.class), any(LocalDateTime.class), any(LocalDateTime.class)
        )).willReturn(org.mockito.Mockito.mock(OutboxEvent.class));
        given(outboxEventRepository.save(any(OutboxEvent.class)))
                .willAnswer(invocation -> invocation.getArgument(0));
    }

    private static Message message(Long messageId, String content) {
        Message message = Message.builder()
                .chatId(CHAT_ID)
                .role(MessageRole.USER)
                .content(content)
                .build();
        ReflectionTestUtils.setField(message, "id", messageId);
        ReflectionTestUtils.setField(message, "createdAt", LocalDateTime.of(2026, 9, 17, 10, 0));
        return message;
    }

    private ILoggingEvent singleEvent() {
        List<ILoggingEvent> events = appender.list;
        assertThat(events).hasSize(1);
        return events.get(0);
    }

    private Map<String, String> keyValues(ILoggingEvent event) {
        return event.getKeyValuePairs().stream()
                .collect(Collectors.toMap(
                        pair -> pair.key,
                        pair -> String.valueOf(pair.value)
                ));
    }

    private String loggedText(ILoggingEvent event) {
        return event.getFormattedMessage() + " " + keyValues(event).values();
    }
}
