package com.ssafy._dollars.global.warmup;

import com.ssafy._dollars.domain.auth.jwt.JwtProperties;
import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.time.Duration;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;

class WarmupRunnerTest {

    private static final String SECRET = "warmup-test-secret-warmup-test-secret-0123456789";

    private final JwtProvider jwtProvider = new JwtProvider(new JwtProperties(SECRET, 60_000, 60_000));
    private HttpServer server;

    @AfterEach
    void stop() {
        if (server != null) {
            server.stop(0);
        }
    }

    private URI serve(int status, AtomicInteger hits, Set<String> authorizations) throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/api/v1/chats", exchange -> {
            hits.incrementAndGet();
            authorizations.add(String.valueOf(exchange.getRequestHeaders().getFirst("Authorization")));
            exchange.sendResponseHeaders(status, -1);
            exchange.close();
        });
        server.start();
        return URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/api/v1/chats");
    }

    private WarmupRunner runner(Duration duration) {
        return new WarmupRunner(new WarmupProperties(true, duration, 2, null), jwtProvider, new MockEnvironment());
    }

    @Test
    @DisplayName("지정한 시간 동안 내부 토큰으로 대상 경로를 반복 호출한다")
    void callsPathWithInternalAccessToken() throws IOException {
        AtomicInteger hits = new AtomicInteger();
        Set<String> authorizations = ConcurrentHashMap.newKeySet();
        URI uri = serve(200, hits, authorizations);

        WarmupRunner.Result result = runner(Duration.ofMillis(300)).warmUp(uri);

        assertThat(result.ok()).isPositive().isEqualTo(hits.get());
        assertThat(result.failed()).isZero();
        assertThat(authorizations).singleElement().satisfies(header -> {
            assertThat(header).startsWith("Bearer ");
            String token = header.substring("Bearer ".length());
            assertThat(jwtProvider.validAccess(token)).isTrue();
            assertThat(jwtProvider.getUserId(jwtProvider.parse(token))).isEqualTo(WarmupRunner.WARMUP_USER_ID);
        });
    }

    @Test
    @DisplayName("오류 응답은 실패로 세기만 하고 기동을 막지 않는다")
    void countsErrorsWithoutThrowing() throws IOException {
        AtomicInteger hits = new AtomicInteger();
        URI uri = serve(500, hits, ConcurrentHashMap.newKeySet());

        WarmupRunner.Result result = runner(Duration.ofMillis(200)).warmUp(uri);

        assertThat(result.ok()).isZero();
        assertThat(result.failed()).isPositive().isEqualTo(hits.get());
    }

    @Test
    @DisplayName("서버 포트를 모르면 건너뛴다")
    void skipsWithoutServerPort() {
        runner(Duration.ofMillis(100)).run(null);
    }

    @Test
    @DisplayName("설정이 비면 기본값을 쓴다")
    void propertiesDefaults() {
        WarmupProperties properties = new WarmupProperties(true, null, 0, " ");

        assertThat(properties.duration()).isEqualTo(Duration.ofSeconds(20));
        assertThat(properties.concurrency()).isEqualTo(4);
        assertThat(properties.path()).isEqualTo("/api/v1/chats");
    }
}
