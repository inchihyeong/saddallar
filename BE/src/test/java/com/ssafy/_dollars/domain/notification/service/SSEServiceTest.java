package com.ssafy._dollars.domain.notification.service;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import java.io.IOException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Consumer;
import java.util.stream.Collectors;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
public class SSEServiceTest {

    private final List<SseEmitter> created = new ArrayList<>();
    private final Logger logger = (Logger) org.slf4j.LoggerFactory.getLogger(SseEmitterRegistry.class);
    private SseEmitterRegistry registry;
    private SimpleMeterRegistry meterRegistry;
    private ListAppender<ILoggingEvent> appender;

    @BeforeEach
    void setUp() {
        appender = new ListAppender<>();
        appender.start();
        logger.addAppender(appender);
        meterRegistry = new SimpleMeterRegistry();
        registry = new SseEmitterRegistry(
                () -> {
                    SseEmitter emitter = spy(new SseEmitter(0L));
                    created.add(emitter);
                    return emitter;
                },
                meterRegistry
        );
    }

    @AfterEach
    void tearDown() {
        logger.detachAppender(appender);
        appender.stop();
    }

    @Test
    @DisplayName(value = "구독하면 connected라는 이벤트가 온다.")
    public void connectedTest() throws IOException {
        registry.subscribe(1L);

        ArgumentCaptor<SseEmitter.SseEventBuilder> captor =
                ArgumentCaptor.forClass(SseEmitter.SseEventBuilder.class);
        verify(created.get(0)).send(captor.capture());

        String body = captor.getValue().build().stream()
                .map(d -> d.getData().toString())
                .collect(Collectors.joining());
        assertThat(body).contains("event:connected");
    }

    @Test
    @DisplayName("ActiveCount는 유저 수 만큼 늘어난다.")
    public void activeCountTest() throws IOException {
//        given
        Long user1 = 1L;
        Long user2 = 2L;

//        when
        registry.subscribe(user1);
        registry.subscribe(user2);

//        then
        assertThat(registry.activeCount()).isEqualTo(2);
        assertThat(activeConnections()).isEqualTo(2.0);
        assertThat(openedConnections()).isEqualTo(2.0);
        assertThat(meterRegistry.get("sse.connections").counter().getId().getTags()).isEmpty();
        assertThat(meterRegistry.get("sse.disconnects").tag("reason", "completion")
                .counter().getId().getTags())
                .extracting(tag -> tag.getKey())
                .containsExactly("reason");
    }

    @Test
    @DisplayName("연결을 끊어도 유저 수 만큼 ActiveCount가 된다.")
    public void disconnectActiveCountTest() {
//        given
        Long user1 = 1L;
        Long user2 = 2L;

//        when
        registry.subscribe(user1);
        registry.subscribe(user2);

//        then
        assertThat(registry.activeCount()).isEqualTo(2);
        registry.disconnect(user2);
        assertThat(registry.activeCount()).isEqualTo(1);
        assertThat(activeConnections()).isEqualTo(1.0);
        assertThat(disconnects("completion")).isEqualTo(1.0);
    }


    @Test
    @DisplayName("Send에 유저와 메세지를 넣으면 true를 반환하고 이벤트를 전송한다.")
    public void SendTest() throws IOException {
//        given
        Long user1 = 1L;
        Map<String, Object> resMessage = new HashMap<String, Object>();
        registry.subscribe(1L);
        resMessage.put("resultValue", "이 응답은 테스트 응답입니다.");

//        when
        boolean res = registry.send(user1, "응답 메세지",
                resMessage);

//        then
        assertThat(res).isEqualTo(true);
        verify(created.get(0), times(2)).send(any(SseEmitter.SseEventBuilder.class));
    }

    @Test
    @DisplayName("Send에 eventId를 넣으면 SSE id로 전달한다.")
    public void sendWithEventIdTest() throws IOException {
        registry.subscribe(1L);

        registry.send(1L, "ai-chat-event", "event-123", Map.of("status", "PROCESSING"));

        ArgumentCaptor<SseEmitter.SseEventBuilder> captor =
                ArgumentCaptor.forClass(SseEmitter.SseEventBuilder.class);
        verify(created.get(0), times(2)).send(captor.capture());
        assertThat(captor.getAllValues().get(1).build().stream()
                .map(data -> data.getData().toString())
                .collect(Collectors.joining()))
                .contains("id:event-123");
    }

    @Test
    @DisplayName("완료 콜백은 emitter를 정리하고 completion metric을 한 번만 기록한다.")
    void completionCallbackCleansUpConnectionOnce() {
        ControlledEmitter controlled = new ControlledEmitter();
        SimpleMeterRegistry lifecycleMeters = new SimpleMeterRegistry();
        SseEmitterRegistry lifecycleRegistry = registryFor(controlled, lifecycleMeters);

        lifecycleRegistry.subscribe(1L);
        controlled.complete();
        controlled.complete();

        assertThat(lifecycleRegistry.activeCount()).isZero();
        assertThat(activeConnections(lifecycleMeters)).isZero();
        assertThat(disconnects(lifecycleMeters, "completion")).isEqualTo(1.0);
        assertThat(disconnects(lifecycleMeters, "timeout")).isZero();
        assertThat(disconnects(lifecycleMeters, "error")).isZero();
    }

    @Test
    @DisplayName("timeout 콜백은 emitter를 정리하고 timeout metric을 기록한다.")
    void timeoutCallbackCleansUpConnection() {
        ControlledEmitter controlled = new ControlledEmitter();
        SimpleMeterRegistry lifecycleMeters = new SimpleMeterRegistry();
        SseEmitterRegistry lifecycleRegistry = registryFor(controlled, lifecycleMeters);

        lifecycleRegistry.subscribe(1L);
        controlled.timeout();

        assertThat(lifecycleRegistry.activeCount()).isZero();
        assertThat(activeConnections(lifecycleMeters)).isZero();
        assertThat(disconnects(lifecycleMeters, "timeout")).isEqualTo(1.0);
    }

    @Test
    @DisplayName("오류 콜백은 emitter를 정리하고 error metric을 기록한다.")
    void errorCallbackCleansUpConnection() {
        ControlledEmitter controlled = new ControlledEmitter();
        SimpleMeterRegistry lifecycleMeters = new SimpleMeterRegistry();
        SseEmitterRegistry lifecycleRegistry = registryFor(controlled, lifecycleMeters);

        lifecycleRegistry.subscribe(1L);
        controlled.error(new IOException("client disconnected"));

        assertThat(lifecycleRegistry.activeCount()).isZero();
        assertThat(activeConnections(lifecycleMeters)).isZero();
        assertThat(disconnects(lifecycleMeters, "error")).isEqualTo(1.0);
    }

    @Test
    @DisplayName("SSE lifecycle은 connection 식별자와 종료 사유를 structured log로 남긴다.")
    void emitsStructuredLifecycleLogs() {
        ControlledEmitter controlled = new ControlledEmitter();
        SseEmitterRegistry lifecycleRegistry = registryFor(controlled, new SimpleMeterRegistry());

        lifecycleRegistry.subscribe(1L);
        controlled.error(new IOException("client disconnected"));

        Map<String, String> connected = keyValues(event("sse_connected"));
        assertThat(connected)
                .containsEntry("userId", "1")
                .containsKey("connectionId")
                .containsEntry("activeConnections", "1");
        assertThat(connected.get("connectionId")).isNotBlank();

        assertThat(keyValues(event("sse_error")))
                .containsEntry("userId", "1")
                .containsEntry("errorType", "IOException")
                .containsKey("durationMs");
    }

    @Test
    @DisplayName("이전 연결의 늦은 콜백은 교체된 새 연결을 제거하지 않는다.")
    void delayedCallbackFromReplacedConnectionDoesNotRemoveCurrentConnection() {
        ControlledEmitter first = new ControlledEmitter();
        ControlledEmitter second = new ControlledEmitter();
        AtomicInteger index = new AtomicInteger();
        SimpleMeterRegistry lifecycleMeters = new SimpleMeterRegistry();
        SseEmitterRegistry lifecycleRegistry = new SseEmitterRegistry(
                () -> index.getAndIncrement() == 0 ? first.emitter : second.emitter,
                lifecycleMeters
        );

        lifecycleRegistry.subscribe(1L);
        lifecycleRegistry.subscribe(1L);
        first.complete();

        assertThat(lifecycleRegistry.activeCount()).isEqualTo(1);
        assertThat(activeConnections(lifecycleMeters)).isEqualTo(1.0);
        second.complete();
        assertThat(lifecycleRegistry.activeCount()).isZero();
        assertThat(disconnects(lifecycleMeters, "completion")).isEqualTo(2.0);
    }

    private SseEmitterRegistry registryFor(ControlledEmitter controlled, SimpleMeterRegistry meters) {
        return new SseEmitterRegistry(() -> controlled.emitter, meters);
    }

    private double activeConnections() {
        return activeConnections(meterRegistry);
    }

    private double activeConnections(SimpleMeterRegistry meters) {
        return meters.get("sse.connections.active").gauge().value();
    }

    private double openedConnections() {
        return meterRegistry.get("sse.connections").counter().count();
    }

    private double disconnects(String reason) {
        return disconnects(meterRegistry, reason);
    }

    private double disconnects(SimpleMeterRegistry meters, String reason) {
        return meters.get("sse.disconnects").tag("reason", reason).counter().count();
    }

    private ILoggingEvent event(String name) {
        return appender.list.stream()
                .filter(event -> name.equals(keyValues(event).get("event")))
                .findFirst()
                .orElseThrow();
    }

    private Map<String, String> keyValues(ILoggingEvent event) {
        return event.getKeyValuePairs().stream()
                .collect(Collectors.toMap(pair -> pair.key, pair -> String.valueOf(pair.value)));
    }

    private static final class ControlledEmitter {

        private final SseEmitter emitter = mock(SseEmitter.class);
        private Runnable onCompletion;
        private Runnable onTimeout;
        private Consumer<Throwable> onError;

        private ControlledEmitter() {
            doAnswer(invocation -> {
                onCompletion = invocation.getArgument(0);
                return null;
            }).when(emitter).onCompletion(any(Runnable.class));
            doAnswer(invocation -> {
                onTimeout = invocation.getArgument(0);
                return null;
            }).when(emitter).onTimeout(any(Runnable.class));
            doAnswer(invocation -> {
                onError = invocation.getArgument(0);
                return null;
            }).when(emitter).onError(any());
        }

        private void complete() {
            onCompletion.run();
        }

        private void timeout() {
            onTimeout.run();
        }

        private void error(Throwable error) {
            onError.accept(error);
        }
    }
}
