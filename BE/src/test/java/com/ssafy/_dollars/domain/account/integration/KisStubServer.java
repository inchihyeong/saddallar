package com.ssafy._dollars.domain.account.integration;

import static java.nio.charset.StandardCharsets.UTF_8;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

/** Small in-process KIS HTTP fixture. It never logs or persists request bodies. */
final class KisStubServer implements AutoCloseable {

    private static final String ACCESS_TOKEN = "E2E_KIS_ACCESS_TOKEN";
    private static final ZoneId KIS_ZONE = ZoneId.of("Asia/Seoul");
    private static final DateTimeFormatter KIS_EXPIRY_FORMAT =
            DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
    private static final String BALANCE_RESPONSE = """
            {
              "rt_cd": "0",
              "msg_cd": "MCA00000",
              "msg1": "정상 처리되었습니다.",
              "output1": []
            }
            """;

    private final HttpServer server;
    private final ExecutorService executor = Executors.newCachedThreadPool();
    private final AtomicInteger tokenRequestCount = new AtomicInteger();
    private final AtomicInteger balanceRequestCount = new AtomicInteger();
    private final AtomicReference<RequestSnapshot> lastTokenRequest = new AtomicReference<>();
    private final AtomicReference<RequestSnapshot> lastBalanceRequest = new AtomicReference<>();
    private final AtomicBoolean tokenFailure = new AtomicBoolean();
    private volatile CountDownLatch tokenEntered = new CountDownLatch(0);
    private volatile CountDownLatch tokenRelease = new CountDownLatch(0);

    private KisStubServer(HttpServer server) {
        this.server = server;
        server.createContext("/oauth2/tokenP", this::handleToken);
        server.createContext("/uapi/domestic-stock/v1/trading/inquire-balance", this::handleBalance);
        server.setExecutor(executor);
        server.start();
    }

    static KisStubServer start() {
        try {
            return new KisStubServer(HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0));
        } catch (IOException exception) {
            throw new IllegalStateException("Unable to start KIS test stub", exception);
        }
    }

    String baseUrl() {
        return "http://127.0.0.1:" + server.getAddress().getPort();
    }

    String accessToken() {
        return ACCESS_TOKEN;
    }

    void reset() {
        tokenRequestCount.set(0);
        balanceRequestCount.set(0);
        lastTokenRequest.set(null);
        lastBalanceRequest.set(null);
        tokenFailure.set(false);
        tokenEntered = new CountDownLatch(0);
        tokenRelease = new CountDownLatch(0);
    }

    void rejectTokenRequests() {
        tokenFailure.set(true);
    }

    void blockTokenRequests() {
        tokenEntered = new CountDownLatch(1);
        tokenRelease = new CountDownLatch(1);
    }

    boolean awaitTokenEntered(long timeout, TimeUnit unit) throws InterruptedException {
        return tokenEntered.await(timeout, unit);
    }

    void releaseToken() {
        tokenRelease.countDown();
    }

    int tokenRequestCount() {
        return tokenRequestCount.get();
    }

    int balanceRequestCount() {
        return balanceRequestCount.get();
    }

    RequestSnapshot lastTokenRequest() {
        return lastTokenRequest.get();
    }

    RequestSnapshot lastBalanceRequest() {
        return lastBalanceRequest.get();
    }

    private void handleToken(HttpExchange exchange) throws IOException {
        try (exchange) {
            String requestBody = new String(exchange.getRequestBody().readAllBytes(), UTF_8);
            tokenRequestCount.incrementAndGet();
            lastTokenRequest.set(RequestSnapshot.from(exchange, requestBody));
            tokenEntered.countDown();
            if (!awaitRelease()) {
                return;
            }
            if (tokenFailure.get()) {
                respond(exchange, 400, "invalid credentials");
            } else {
                respond(exchange, 200, successTokenResponse());
            }
        }
    }

    private void handleBalance(HttpExchange exchange) throws IOException {
        try (exchange) {
            balanceRequestCount.incrementAndGet();
            lastBalanceRequest.set(RequestSnapshot.from(exchange));
            exchange.getRequestBody().readAllBytes();
            respond(exchange, 200, BALANCE_RESPONSE);
        }
    }

    private boolean awaitRelease() {
        try {
            return tokenRelease.await(30, TimeUnit.SECONDS);
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            return false;
        }
    }

    private static String successTokenResponse() {
        String expiresAt = LocalDateTime.now(KIS_ZONE)
                .plusHours(1)
                .format(KIS_EXPIRY_FORMAT);
        return """
                {
                  "access_token": "%s",
                  "token_type": "Bearer",
                  "expires_in": 3600,
                  "access_token_token_expired": "%s"
                }
                """.formatted(ACCESS_TOKEN, expiresAt);
    }

    private static void respond(HttpExchange exchange, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
    }

    @Override
    public void close() {
        server.stop(0);
        executor.shutdownNow();
    }

    record RequestSnapshot(String method, String path, String query, Map<String, String> headers, String body) {
        static RequestSnapshot from(HttpExchange exchange) {
            return from(exchange, "");
        }

        static RequestSnapshot from(HttpExchange exchange, String body) {
            Map<String, String> headers = new java.util.HashMap<>();
            exchange.getRequestHeaders().forEach((name, values) -> {
                if (!values.isEmpty()) {
                    headers.put(name.toLowerCase(java.util.Locale.ROOT), values.get(0));
                }
            });
            return new RequestSnapshot(
                    exchange.getRequestMethod(),
                    exchange.getRequestURI().getPath(),
                    exchange.getRequestURI().getRawQuery(),
                    Map.copyOf(headers),
                    body
            );
        }

        String header(String name) {
            return headers.get(name.toLowerCase(java.util.Locale.ROOT));
        }

        @Override
        public String toString() {
            return "RequestSnapshot[method=" + method + ", path=" + path
                    + ", query=" + query + ", headers=<redacted>, body=<redacted>]";
        }
    }
}
