package com.ssafy._dollars.domain.chat.service;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.ssafy._dollars.domain.chat.dto.response.ChatPageResponse;
import com.ssafy._dollars.domain.chat.dto.response.ChatResponse;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.hibernate.exception.ConstraintViolationException;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.dao.InvalidDataAccessResourceUsageException;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.SliceImpl;
import org.springframework.jdbc.CannotGetJdbcConnectionException;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.CannotCreateTransactionException;

import java.sql.SQLException;
import java.time.Clock;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.stream.Collectors;
import java.util.stream.Stream;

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
class ChatServiceTest {

    private static final Long USER_ID = 1L;
    private static final String MESSAGE = "삼성전자 5주 매수 준비해줘";

    @Mock
    ChatRepository chatRepository;

    private ChatService chatService;
    private final Logger logger = (Logger) LoggerFactory.getLogger(ChatService.class);
    private ListAppender<ILoggingEvent> appender;

    @BeforeEach
    void setUp() {
        chatService = new ChatService(
                chatRepository,
                Clock.fixed(LocalDateTime.of(2026, 9, 18, 4, 30).toInstant(ZoneOffset.UTC), ZoneOffset.UTC)
        );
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
    @DisplayName("50자 이하 메시지는 그대로 제목이 된다")
    void keepsShortMessage() {
        assertThat(ChatService.createTitle("삼성전자 5주 매수 준비해줘"))
                .isEqualTo("삼성전자 5주 매수 준비해줘");
    }

    @Test
    @DisplayName("앞뒤 공백은 제거한다")
    void stripsWhitespace() {
        assertThat(ChatService.createTitle("   오늘 시장 알려줘  "))
                .isEqualTo("오늘 시장 알려줘");
    }

    @Test
    @DisplayName("정확히 50자면 자르지 않는다")
    void keepsExactlyFifty() {
        String fifty = "가".repeat(50);

        assertThat(ChatService.createTitle(fifty)).isEqualTo(fifty);
    }

    @Test
    @DisplayName("50자를 넘으면 49자 + 말줄임표로 총 50자가 된다")
    void truncatesWithEllipsis() {
        String title = ChatService.createTitle("가".repeat(51));

        assertThat(title).isEqualTo("가".repeat(49) + "…");
        assertThat(title.codePointCount(0, title.length())).isEqualTo(50);
    }

    @Test
    @DisplayName("이모지가 경계에 걸려도 반쪽으로 깨지지 않는다")
    void doesNotSplitSurrogatePair() {
        String title = ChatService.createTitle("😀".repeat(60));

        assertThat(title).isEqualTo("😀".repeat(49) + "…");
        assertThat(title.codePointCount(0, title.length())).isEqualTo(50);
    }

    @Test
    @DisplayName("저장에 성공하면 chat_create_completed 로그를 남기고 메시지 내용은 남기지 않는다")
    void logsCompletedEventWithoutMessageContent() {
        givenSavedWithId(7L);

        ChatResponse response = chatService.create(USER_ID, MESSAGE);

        assertThat(response.chatId()).isEqualTo(7L);
        assertThat(response.chatTitle()).isEqualTo(MESSAGE);

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.INFO);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_create_completed")
                .containsEntry("chatId", "7")
                .containsEntry("titleTruncated", "false")
                .doesNotContainKey("userId");
        assertThat(event.getThrowableProxy()).isNull();
        assertThat(loggedText(event)).doesNotContain(MESSAGE);
    }

    @Test
    @DisplayName("제목이 잘리면 titleTruncated=true 로 남긴다")
    void logsTitleTruncated() {
        givenSavedWithId(8L);

        chatService.create(USER_ID, "가".repeat(60));

        assertThat(keyValues(singleEvent())).containsEntry("titleTruncated", "true");
    }

    @Test
    @DisplayName("사용자 FK 위반이면 UNAUTHORIZED 로 바꾸고 WARN 로그를 남긴다")
    void mapsUserForeignKeyViolationToUnauthorized() {
        given(chatRepository.saveAndFlush(any(Chat.class))).willThrow(
                constraintViolation("fk_chats_user")
        );

        assertThatThrownBy(() -> chatService.create(USER_ID, MESSAGE))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.UNAUTHORIZED)
                );

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.WARN);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_create_failed")
                .containsEntry("reason", "USER_NOT_FOUND")
                .containsEntry("exception_type", "DataIntegrityViolationException");
        assertThat(event.getThrowableProxy()).isNull();
        assertThat(loggedText(event)).doesNotContain(MESSAGE);
    }

    @Test
    @DisplayName("다른 무결성 위반은 INTERNAL_ERROR 로 바꾸고 원인과 함께 ERROR 로그를 남긴다")
    void mapsOtherIntegrityViolationToInternalError() {
        given(chatRepository.saveAndFlush(any(Chat.class))).willThrow(
                constraintViolation("some_other_constraint")
        );

        assertThatThrownBy(() -> chatService.create(USER_ID, MESSAGE))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.INTERNAL_ERROR)
                );

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.ERROR);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_create_failed")
                .containsEntry("reason", "DATA_INTEGRITY_VIOLATION");
        assertThat(event.getThrowableProxy()).isNotNull();
    }

    @ParameterizedTest(name = "{0} -> SERVICE_UNAVAILABLE")
    @MethodSource("unavailableFailures")
    @DisplayName("DB 연결 실패나 타임아웃은 SERVICE_UNAVAILABLE 로 바꾸고 ERROR 로그를 남긴다")
    void mapsDatabaseUnavailableToServiceUnavailable(String exceptionType, RuntimeException failure) {
        given(chatRepository.saveAndFlush(any(Chat.class))).willThrow(failure);

        assertThatThrownBy(() -> chatService.create(USER_ID, MESSAGE))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.SERVICE_UNAVAILABLE)
                );

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.ERROR);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_create_failed")
                .containsEntry("reason", "DATABASE_UNAVAILABLE")
                .containsEntry("exception_type", exceptionType);
        assertThat(event.getThrowableProxy()).isNotNull();
    }

    static Stream<Arguments> unavailableFailures() {
        return Stream.of(
                Arguments.of(
                        "CannotGetJdbcConnectionException",
                        new CannotGetJdbcConnectionException("connection refused")
                ),
                Arguments.of(
                        "CannotCreateTransactionException",
                        new CannotCreateTransactionException("could not open connection")
                ),
                Arguments.of(
                        "QueryTimeoutException",
                        new QueryTimeoutException("query timeout")
                )
        );
    }

    @Test
    @DisplayName("그 밖의 DB 오류는 INTERNAL_ERROR 로 바꾸고 ERROR 로그를 남긴다")
    void mapsOtherDataAccessFailureToInternalError() {
        given(chatRepository.saveAndFlush(any(Chat.class))).willThrow(
                new InvalidDataAccessResourceUsageException("bad grammar")
        );

        assertThatThrownBy(() -> chatService.create(USER_ID, MESSAGE))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.INTERNAL_ERROR)
                );

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.ERROR);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_create_failed")
                .containsEntry("reason", "DATABASE_ERROR")
                .containsEntry("exception_type", "InvalidDataAccessResourceUsageException");
    }

    @Test
    @DisplayName("DB 예외가 아니면 감싸지 않고 그대로 전파해 전역 핸들러가 처리하게 한다")
    void doesNotSwallowNonDatabaseFailures() {
        IllegalStateException failure = new IllegalStateException("unexpected");
        given(chatRepository.saveAndFlush(any(Chat.class))).willThrow(failure);

        assertThatThrownBy(() -> chatService.create(USER_ID, MESSAGE)).isSameAs(failure);
        assertThat(appender.list).isEmpty();
    }

    @Test
    @DisplayName("커서가 없으면 가장 큰 번호를 기준으로 첫 페이지를 조회한다")
    void firstPageUsesMaxCursor() {
        Pageable pageable = PageRequest.of(0, 2);
        given(chatRepository.findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                eq(USER_ID), eq(Long.MAX_VALUE), eq(pageable)
        )).willReturn(new SliceImpl<>(List.of(chat(10L, "열 번째"), chat(9L, "아홉 번째")), pageable, true));

        ChatPageResponse response = chatService.getChats(USER_ID, null, 2);

        assertThat(response.chats()).extracting(ChatResponse::chatId).containsExactly(10L, 9L);
        assertThat(response.chats()).extracting(ChatResponse::chatTitle).containsExactly("열 번째", "아홉 번째");
        assertThat(response.hasNext()).isTrue();
        assertThat(response.nextCursor()).isEqualTo(9L);
    }

    @Test
    @DisplayName("커서가 있으면 그 번호보다 작은 방을 조회한다")
    void nextPageUsesGivenCursor() {
        Pageable pageable = PageRequest.of(0, 2);
        given(chatRepository.findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                eq(USER_ID), eq(9L), eq(pageable)
        )).willReturn(new SliceImpl<>(List.of(chat(8L, "여덟 번째"), chat(7L, "일곱 번째")), pageable, true));

        ChatPageResponse response = chatService.getChats(USER_ID, 9L, 2);

        assertThat(response.chats()).extracting(ChatResponse::chatId).containsExactly(8L, 7L);
        assertThat(response.nextCursor()).isEqualTo(7L);
    }

    @Test
    @DisplayName("마지막 페이지면 hasNext=false, nextCursor=null 이다")
    void lastPageHasNoNextCursor() {
        Pageable pageable = PageRequest.of(0, 20);
        given(chatRepository.findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                eq(USER_ID), eq(3L), eq(pageable)
        )).willReturn(new SliceImpl<>(List.of(chat(2L, "두 번째"), chat(1L, "첫 번째")), pageable, false));

        ChatPageResponse response = chatService.getChats(USER_ID, 3L, 20);

        assertThat(response.chats()).hasSize(2);
        assertThat(response.hasNext()).isFalse();
        assertThat(response.nextCursor()).isNull();
    }

    @Test
    @DisplayName("방이 하나도 없으면 빈 목록을 돌려준다")
    void emptyList() {
        Pageable pageable = PageRequest.of(0, 20);
        given(chatRepository.findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                eq(USER_ID), eq(Long.MAX_VALUE), eq(pageable)
        )).willReturn(new SliceImpl<>(List.of(), pageable, false));

        ChatPageResponse response = chatService.getChats(USER_ID, null, 20);

        assertThat(response.chats()).isEmpty();
        assertThat(response.hasNext()).isFalse();
        assertThat(response.nextCursor()).isNull();
        assertThat(appender.list).isEmpty();
    }

    @Test
    @DisplayName("목록 조회 중 DB 연결 실패면 SERVICE_UNAVAILABLE 로 바꾸고 chat_list_failed 로그를 남긴다")
    void listMapsDatabaseUnavailableToServiceUnavailable() {
        given(chatRepository.findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                eq(USER_ID), anyLong(), any(Pageable.class)
        )).willThrow(new CannotCreateTransactionException("could not open connection"));

        assertThatThrownBy(() -> chatService.getChats(USER_ID, null, 20))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.SERVICE_UNAVAILABLE)
                );

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.ERROR);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_list_failed")
                .containsEntry("reason", "DATABASE_UNAVAILABLE")
                .containsEntry("exception_type", "CannotCreateTransactionException");
        assertThat(event.getThrowableProxy()).isNotNull();
    }

    @Test
    @DisplayName("목록 조회 중 그 밖의 DB 오류면 INTERNAL_ERROR 로 바꾸고 chat_list_failed 로그를 남긴다")
    void listMapsOtherDataAccessFailureToInternalError() {
        given(chatRepository.findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                eq(USER_ID), anyLong(), any(Pageable.class)
        )).willThrow(new InvalidDataAccessResourceUsageException("bad grammar"));

        assertThatThrownBy(() -> chatService.getChats(USER_ID, null, 20))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.INTERNAL_ERROR)
                );

        assertThat(keyValues(singleEvent()))
                .containsEntry("event", "chat_list_failed")
                .containsEntry("reason", "DATABASE_ERROR");
    }

    @Test
    @DisplayName("삭제에 성공하면 chat_delete_completed 로그를 남긴다")
    void logsDeleteCompleted() {
        given(chatRepository.softDelete(eq(7L), eq(USER_ID), any(LocalDateTime.class))).willReturn(1);

        chatService.delete(USER_ID, 7L);

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.INFO);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_delete_completed")
                .containsEntry("chatId", "7");
    }

    @Test
    @DisplayName("바뀐 행이 없으면 RESOURCE_NOT_FOUND 로 바꾸고 WARN 로그를 남긴다")
    void mapsNothingDeletedToResourceNotFound() {
        given(chatRepository.softDelete(anyLong(), anyLong(), any(LocalDateTime.class))).willReturn(0);

        assertThatThrownBy(() -> chatService.delete(USER_ID, 7L))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.RESOURCE_NOT_FOUND)
                );

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.WARN);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_delete_failed")
                .containsEntry("reason", "CHAT_NOT_FOUND")
                .containsEntry("chatId", "7");
    }

    @Test
    @DisplayName("삭제 중 DB 연결 실패면 SERVICE_UNAVAILABLE 로 바꾸고 chat_delete_failed 로그를 남긴다")
    void deleteMapsDatabaseUnavailableToServiceUnavailable() {
        given(chatRepository.softDelete(anyLong(), anyLong(), any(LocalDateTime.class)))
                .willThrow(new CannotCreateTransactionException("could not open connection"));

        assertThatThrownBy(() -> chatService.delete(USER_ID, 7L))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.SERVICE_UNAVAILABLE)
                );

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.ERROR);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_delete_failed")
                .containsEntry("reason", "DATABASE_UNAVAILABLE")
                .containsEntry("exception_type", "CannotCreateTransactionException");
        assertThat(event.getThrowableProxy()).isNotNull();
    }

    @Test
    @DisplayName("삭제 중 그 밖의 DB 오류면 INTERNAL_ERROR 로 바꾸고 chat_delete_failed 로그를 남긴다")
    void deleteMapsOtherDataAccessFailureToInternalError() {
        given(chatRepository.softDelete(anyLong(), anyLong(), any(LocalDateTime.class)))
                .willThrow(new InvalidDataAccessResourceUsageException("bad grammar"));

        assertThatThrownBy(() -> chatService.delete(USER_ID, 7L))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.INTERNAL_ERROR)
                );

        assertThat(keyValues(singleEvent()))
                .containsEntry("event", "chat_delete_failed")
                .containsEntry("reason", "DATABASE_ERROR");
    }

    @Test
    @DisplayName("제목 수정은 앞뒤 공백을 제거한 값으로 저장하고 로그에 제목을 남기지 않는다")
    void updatesTitleWithStrippedValueWithoutLoggingTitle() {
        given(chatRepository.updateTitle(eq(7L), eq(USER_ID), eq("계좌 123-456 분석"), any(LocalDateTime.class)))
                .willReturn(1);
        given(chatRepository.findByIdAndUserIdAndDeletedFalse(7L, USER_ID))
                .willReturn(Optional.of(chat(7L, "계좌 123-456 분석")));

        ChatResponse response = chatService.updateTitle(USER_ID, 7L, "  계좌 123-456 분석  ");

        assertThat(response.chatTitle()).isEqualTo("계좌 123-456 분석");
        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.INFO);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_title_update_completed")
                .containsEntry("chatId", "7")
                .containsEntry("titleLength", "13");
        assertThat(loggedText(event)).doesNotContain("123-456").doesNotContain("분석");
    }

    @Test
    @DisplayName("제목 길이는 사람이 보는 글자 수로 세어 이모지 50개는 통과하고 51개는 INVALID_INPUT 이다")
    void countsTitleLengthByCodePoints() {
        String fiftyEmoji = "😀".repeat(50);
        given(chatRepository.updateTitle(eq(7L), eq(USER_ID), eq(fiftyEmoji), any(LocalDateTime.class)))
                .willReturn(1);
        given(chatRepository.findByIdAndUserIdAndDeletedFalse(7L, USER_ID))
                .willReturn(Optional.of(chat(7L, fiftyEmoji)));

        assertThat(chatService.updateTitle(USER_ID, 7L, fiftyEmoji).chatTitle()).isEqualTo(fiftyEmoji);

        String fiftyOneEmoji = "😀".repeat(51);
        assertThatThrownBy(() -> chatService.updateTitle(USER_ID, 7L, fiftyOneEmoji))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.INVALID_INPUT)
                );
        verify(chatRepository, never())
                .updateTitle(anyLong(), anyLong(), eq(fiftyOneEmoji), any(LocalDateTime.class));
    }

    @Test
    @DisplayName("공백뿐인 제목은 DB 를 건드리지 않고 INVALID_INPUT 이다")
    void rejectsBlankTitleBeforeTouchingDatabase() {
        assertThatThrownBy(() -> chatService.updateTitle(USER_ID, 7L, "   "))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.INVALID_INPUT)
                );

        verify(chatRepository, never()).updateTitle(anyLong(), anyLong(), anyString(), any(LocalDateTime.class));
    }

    @Test
    @DisplayName("바뀐 행이 없으면 다시 조회하지 않고 RESOURCE_NOT_FOUND 와 WARN 로그를 남긴다")
    void mapsNothingUpdatedToResourceNotFound() {
        given(chatRepository.updateTitle(anyLong(), anyLong(), anyString(), any(LocalDateTime.class)))
                .willReturn(0);

        assertThatThrownBy(() -> chatService.updateTitle(USER_ID, 7L, "새 제목"))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.RESOURCE_NOT_FOUND)
                );

        verify(chatRepository, never()).findByIdAndUserIdAndDeletedFalse(anyLong(), anyLong());
        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.WARN);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_title_update_failed")
                .containsEntry("reason", "CHAT_NOT_FOUND")
                .containsEntry("chatId", "7");
    }

    @Test
    @DisplayName("수정 직후 방이 삭제돼 다시 조회되지 않으면 RESOURCE_NOT_FOUND 이다")
    void mapsDeletedRightAfterUpdateToResourceNotFound() {
        given(chatRepository.updateTitle(eq(7L), eq(USER_ID), eq("새 제목"), any(LocalDateTime.class)))
                .willReturn(1);
        given(chatRepository.findByIdAndUserIdAndDeletedFalse(7L, USER_ID)).willReturn(Optional.empty());

        assertThatThrownBy(() -> chatService.updateTitle(USER_ID, 7L, "새 제목"))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.RESOURCE_NOT_FOUND)
                );
    }

    @Test
    @DisplayName("제목 수정 중 DB 연결 실패면 SERVICE_UNAVAILABLE 로 바꾸고 ERROR 로그를 남긴다")
    void titleUpdateMapsDatabaseUnavailableToServiceUnavailable() {
        given(chatRepository.updateTitle(anyLong(), anyLong(), anyString(), any(LocalDateTime.class)))
                .willThrow(new CannotCreateTransactionException("could not open connection"));

        assertThatThrownBy(() -> chatService.updateTitle(USER_ID, 7L, "새 제목"))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.SERVICE_UNAVAILABLE)
                );

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.ERROR);
        assertThat(keyValues(event))
                .containsEntry("event", "chat_title_update_failed")
                .containsEntry("reason", "DATABASE_UNAVAILABLE")
                .containsEntry("exception_type", "CannotCreateTransactionException");
        assertThat(event.getThrowableProxy()).isNotNull();
    }

    @Test
    @DisplayName("제목 수정 중 그 밖의 DB 오류면 INTERNAL_ERROR 로 바꾼다")
    void titleUpdateMapsOtherDataAccessFailureToInternalError() {
        given(chatRepository.updateTitle(anyLong(), anyLong(), anyString(), any(LocalDateTime.class)))
                .willThrow(new InvalidDataAccessResourceUsageException("bad grammar"));

        assertThatThrownBy(() -> chatService.updateTitle(USER_ID, 7L, "새 제목"))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.INTERNAL_ERROR)
                );

        assertThat(keyValues(singleEvent()))
                .containsEntry("event", "chat_title_update_failed")
                .containsEntry("reason", "DATABASE_ERROR");
    }

    private void givenSavedWithId(Long chatId) {
        given(chatRepository.saveAndFlush(any(Chat.class))).willAnswer(invocation -> {
            Chat chat = invocation.getArgument(0);
            ReflectionTestUtils.setField(chat, "id", chatId);
            return chat;
        });
    }

    private static Chat chat(Long chatId, String title) {
        Chat chat = Chat.builder()
                .userId(USER_ID)
                .title(title)
                .build();
        ReflectionTestUtils.setField(chat, "id", chatId);
        ReflectionTestUtils.setField(chat, "createdAt", LocalDateTime.of(2026, 9, 15, 10, 0));
        return chat;
    }

    private static DataIntegrityViolationException constraintViolation(String constraintName) {
        return new DataIntegrityViolationException(
                "could not execute statement",
                new ConstraintViolationException(
                        "could not execute statement",
                        new SQLException("constraint violation"),
                        "insert into chats",
                        constraintName
                )
        );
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
