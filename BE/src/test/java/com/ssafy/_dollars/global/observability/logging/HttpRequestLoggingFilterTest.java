package com.ssafy._dollars.global.observability.logging;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import jakarta.servlet.ServletException;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

import java.io.IOException;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class HttpRequestLoggingFilterTest {

    private final HttpRequestLoggingFilter filter = new HttpRequestLoggingFilter();
    private final Logger logger = (Logger) LoggerFactory.getLogger(HttpRequestLoggingFilter.class);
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
    void logsOneCompletedEventWithMethodUriStatusAndElapsedTime() throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/api/v1/ibs");
        MockHttpServletResponse response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> response.setStatus(200));

        Map<String, String> values = keyValues(singleEvent());
        assertThat(values)
                .containsEntry("event", "http_request_completed")
                .containsEntry("method", "GET")
                .containsEntry("uri", "/api/v1/ibs")
                .containsEntry("status", "200");
        assertThat(Long.parseLong(values.get("elapsedMs"))).isGreaterThanOrEqualTo(0);
        assertThat(singleEvent().getFormattedMessage())
                .matches("event=http_request_completed method=GET uri=/api/v1/ibs status=200 elapsedMs=\\d+");
    }

    @Test
    void excludesHealthEndpoints() throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/actuator/health/readiness");
        MockHttpServletResponse response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> response.setStatus(200));

        assertThat(appender.list).isEmpty();
    }

    @Test
    void excludesSseSubscribeFromCompletedRequestAccessLogs() throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/api/v1/sse/subscribe");
        MockHttpServletResponse response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> response.setStatus(200));

        assertThat(appender.list).isEmpty();
    }

    @Test
    void excludesQueryStringFromLoggedUri() throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/some/path");
        request.setQueryString("foo=bar");
        MockHttpServletResponse response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> response.setStatus(200));

        ILoggingEvent event = singleEvent();
        assertThat(keyValues(event)).containsEntry("uri", "/some/path");
        assertThat(event.toString()).doesNotContain("foo=bar");
    }

    @Test
    void logsHandledNotFoundStatusWithoutChangingTheResponse() throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/api/v1/unknown");
        MockHttpServletResponse response = new MockHttpServletResponse();

        filter.doFilter(request, response, (req, res) -> response.setStatus(404));

        assertThat(response.getStatus()).isEqualTo(404);
        assertThat(keyValues(singleEvent())).containsEntry("status", "404");
    }

    @Test
    void propagatesExceptionsAndLogsInternalServerErrorStatus() {
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/api/v1/ibs");
        MockHttpServletResponse response = new MockHttpServletResponse();

        assertThatThrownBy(() -> filter.doFilter(request, response, (req, res) -> {
            throw new ServletException("filter-chain-failure");
        })).isInstanceOf(ServletException.class);

        assertThat(keyValues(singleEvent()))
                .containsEntry("event", "http_request_completed")
                .containsEntry("status", "500");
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
