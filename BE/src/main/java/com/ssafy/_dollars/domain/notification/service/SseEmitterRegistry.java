package com.ssafy._dollars.domain.notification.service;

import java.io.IOException;
import java.time.Duration;
import java.util.EnumMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Supplier;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Component
public class SseEmitterRegistry {

    private static final Duration EMITTER_TIMEOUT = Duration.ofMinutes(30);

    private static final String CONNECTED_EVENT = "connected";
    private static final String HEARTBEAT_COMMENT = "heartbeat";

    private final Map<Long, SseConnection> emitters = new ConcurrentHashMap<>();
    private final Supplier<SseEmitter> emitterFactory;
    private final Counter connections;
    private final Map<DisconnectReason, Counter> disconnects = new EnumMap<>(DisconnectReason.class);

    @Autowired
    public SseEmitterRegistry(MeterRegistry meterRegistry) {
        this(() -> new SseEmitter(EMITTER_TIMEOUT.toMillis()), meterRegistry);
    }

    SseEmitterRegistry(Supplier<SseEmitter> emitterFactory, MeterRegistry meterRegistry) {
        this.emitterFactory = emitterFactory;
        this.connections = Counter.builder("sse.connections")
                .description("SSE connections opened")
                .register(meterRegistry);
        for (DisconnectReason reason : DisconnectReason.values()) {
            disconnects.put(
                    reason,
                    Counter.builder("sse.disconnects")
                            .tag("reason", reason.metricTag())
                            .description("SSE connections closed")
                            .register(meterRegistry)
            );
        }
        Gauge.builder("sse.connections.active", this, SseEmitterRegistry::activeCount)
                .description("SSE connections currently retained by this pod")
                .register(meterRegistry);
    }

    public SseEmitter subscribe(Long userId) {
        SseConnection connection = new SseConnection(emitterFactory.get());
        registerLifecycleCallbacks(userId, connection);

        SseConnection previous = emitters.put(userId, connection);
        connections.increment();
        log.atInfo()
                .addKeyValue("event", "sse_connected")
                .addKeyValue("userId", userId)
                .addKeyValue("connectionId", connection.id())
                .addKeyValue("activeConnections", activeCount())
                .log("SSE connection established");
        if (previous != null) {
            complete(userId, previous);
        }

        send(userId, CONNECTED_EVENT, Map.of("userId", userId));
        return connection.emitter();
    }

    public boolean send(Long userId, String eventName, Object data) {
        return send(userId, eventName, null, data);
    }

    public boolean send(Long userId, String eventName, String eventId, Object data) {
        SseConnection connection = emitters.get(userId);
        if (connection == null) {
            return false;
        }

        try {
            SseEmitter.SseEventBuilder builder = SseEmitter.event()
                    .name(eventName)
                    .data(data);
            if (eventId != null) {
                builder.id(eventId);
            }
            connection.emitter().send(builder);
        } catch (IOException | IllegalStateException e) {
            completeWithError(userId, connection, e);
            return false;
        }
        return true;
    }

    public void disconnect(Long userId) {
        SseConnection connection = emitters.get(userId);
        if (connection != null) {
            complete(userId, connection);
        }
    }

    public int activeCount() {
        return emitters.size();
    }

    @Scheduled(fixedRateString = "${sse.heartbeat-interval:20s}")
    void heartbeat() {
        emitters.forEach((userId, connection) -> {
            try {
                connection.emitter().send(SseEmitter.event().comment(HEARTBEAT_COMMENT));
            } catch (IOException | IllegalStateException e) {
                completeWithError(userId, connection, e);
            }
        });
    }

    private void registerLifecycleCallbacks(Long userId, SseConnection connection) {
        connection.emitter().onCompletion(() -> close(userId, connection, DisconnectReason.COMPLETION, null));
        connection.emitter().onTimeout(() -> close(userId, connection, DisconnectReason.TIMEOUT, null));
        connection.emitter().onError(error -> close(userId, connection, DisconnectReason.ERROR, error));
    }

    private void complete(Long userId, SseConnection connection) {
        close(userId, connection, DisconnectReason.COMPLETION, null);
        connection.emitter().complete();
    }

    private void completeWithError(Long userId, SseConnection connection, Exception error) {
        close(userId, connection, DisconnectReason.ERROR, error);
        connection.emitter().completeWithError(error);
    }

    private void close(
            Long userId,
            SseConnection connection,
            DisconnectReason reason,
            Throwable error
    ) {
        if (!connection.closed().compareAndSet(false, true)) {
            return;
        }

        emitters.remove(userId, connection);
        disconnects.get(reason).increment();
        long durationMs = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - connection.connectedAtNanos());

        switch (reason) {
            case COMPLETION -> log.atInfo()
                    .addKeyValue("event", "sse_completed")
                    .addKeyValue("userId", userId)
                    .addKeyValue("connectionId", connection.id())
                    .addKeyValue("durationMs", durationMs)
                    .log("SSE connection completed");
            case TIMEOUT -> log.atInfo()
                    .addKeyValue("event", "sse_timeout")
                    .addKeyValue("userId", userId)
                    .addKeyValue("connectionId", connection.id())
                    .addKeyValue("durationMs", durationMs)
                    .log("SSE connection timed out");
            case ERROR -> log.atWarn()
                    .addKeyValue("event", "sse_error")
                    .addKeyValue("userId", userId)
                    .addKeyValue("connectionId", connection.id())
                    .addKeyValue("durationMs", durationMs)
                    .addKeyValue("errorType", error == null ? "unknown" : error.getClass().getSimpleName())
                    .log("SSE connection failed");
        }
    }

    private enum DisconnectReason {
        COMPLETION("completion"),
        TIMEOUT("timeout"),
        ERROR("error");

        private final String metricTag;

        DisconnectReason(String metricTag) {
            this.metricTag = metricTag;
        }

        private String metricTag() {
            return metricTag;
        }
    }

    private record SseConnection(
            SseEmitter emitter,
            String id,
            long connectedAtNanos,
            AtomicBoolean closed
    ) {
        private SseConnection(SseEmitter emitter) {
            this(emitter, UUID.randomUUID().toString(), System.nanoTime(), new AtomicBoolean());
        }
    }

}
