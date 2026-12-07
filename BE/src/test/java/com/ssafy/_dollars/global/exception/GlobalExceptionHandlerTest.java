package com.ssafy._dollars.global.exception;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.ssafy._dollars.global.response.ApiResponse;
import com.ssafy._dollars.global.response.ErrorCode;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.http.HttpMethod;
import org.springframework.http.ResponseEntity;
import org.springframework.web.context.request.async.AsyncRequestNotUsableException;
import org.springframework.web.servlet.resource.NoResourceFoundException;

import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class GlobalExceptionHandlerTest {

    private final GlobalExceptionHandler handler = new GlobalExceptionHandler();
    private final Logger logger = (Logger) LoggerFactory.getLogger(GlobalExceptionHandler.class);
    private ListAppender<ILoggingEvent> appender;

    @BeforeEach
    void setUp() {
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
    void logsUnhandledExceptionAndPreservesInternalErrorResponse() {
        RuntimeException exception = new RuntimeException("sensitive diagnostic detail");

        ResponseEntity<ApiResponse<Void>> response = handler.handleUnknown(exception);

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.INTERNAL_SERVER_ERROR);
        assertThat(response.getBody()).isEqualTo(ApiResponse.fail(ErrorCode.INTERNAL_ERROR));

        ILoggingEvent event = singleEvent();
        assertThat(event.getLevel()).isEqualTo(Level.ERROR);
        assertThat(keyValues(event))
                .containsEntry("event", "unhandled_exception")
                .containsEntry("status", "500")
                .containsEntry("exception_type", "RuntimeException");
        assertThat(event.getFormattedMessage())
                .isEqualTo("event=unhandled_exception status=500 exception_type=RuntimeException")
                .doesNotContain("sensitive diagnostic detail");
        assertThat(event.getThrowableProxy()).isNotNull();
    }

    @Test
    void preservesBusinessExceptionResponseWithoutErrorLog() {
        ResponseEntity<ApiResponse<Void>> response = handler.handleBusiness(
                new BusinessException(ErrorCode.INVALID_INPUT)
        );

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
        assertThat(response.getBody()).isEqualTo(ApiResponse.fail(ErrorCode.INVALID_INPUT));
        assertThat(appender.list).isEmpty();
    }

    @Test
    void returnsNotFoundWithoutUnhandledExceptionLogForMissingResource() {
        ResponseEntity<ApiResponse<Void>> response = handler.handleNoResource(
                new NoResourceFoundException(HttpMethod.GET, "/api/v1/missing", "api/v1/missing")
        );

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.NOT_FOUND);
        assertThat(response.getBody()).isEqualTo(ApiResponse.fail(ErrorCode.RESOURCE_NOT_FOUND));
        assertThat(appender.list).isEmpty();
    }

    @Test
    void ignoresAsyncRequestNotUsableWithoutUnhandledExceptionLog() {
        handler.handleAsyncRequestNotUsable(
                new AsyncRequestNotUsableException("ServletResponse failed to flushBuffer")
        );

        assertThat(appender.list)
                .extracting(ILoggingEvent::getLevel)
                .doesNotContain(Level.ERROR, Level.WARN);
    }

    private ILoggingEvent singleEvent() {
        List<ILoggingEvent> events = appender.list;
        assertThat(events).hasSize(1);
        return events.get(0);
    }

    private Map<String, String> keyValues(ILoggingEvent event) {
        return event.getKeyValuePairs().stream()
                .collect(java.util.stream.Collectors.toMap(
                        pair -> pair.key,
                        pair -> String.valueOf(pair.value)
                ));
    }
}
