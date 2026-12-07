package com.ssafy._dollars.global.warmup;

import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.user.entity.Role;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.env.Environment;
import org.springframework.http.HttpHeaders;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Drives the hot request path over loopback before the Pod reports Ready.
 *
 * <p>ApplicationRunners run before Spring Boot publishes ReadinessState.ACCEPTING_TRAFFIC,
 * so a replacement Pod joins the Service with warmed-up code instead of taking its full
 * share of traffic cold (B1 Backend Pod failover: ~60 s of 10 s client timeouts right
 * after the new Pod turned Ready). The access token is minted in-process for a user id
 * that does not exist and never leaves the Pod. Failures are logged, never fatal.
 */
@Slf4j
@Component
@RequiredArgsConstructor
@ConditionalOnProperty(prefix = "app.warmup", name = "enabled", havingValue = "true")
public class WarmupRunner implements ApplicationRunner {

    static final long WARMUP_USER_ID = 0L;
    private static final Duration FAILURE_BACKOFF = Duration.ofMillis(50);

    private final WarmupProperties properties;
    private final JwtProvider jwtProvider;
    private final Environment environment;

    @Override
    public void run(ApplicationArguments args) {
        String port = environment.getProperty("local.server.port");
        if (port == null) {
            log.warn("warm-up skipped; local server port is unknown");
            return;
        }
        warmUp(URI.create("http://127.0.0.1:" + port + properties.path()));
    }

    Result warmUp(URI uri) {
        HttpClient client = HttpClient.newBuilder()
                .version(HttpClient.Version.HTTP_1_1)
                .connectTimeout(Duration.ofSeconds(2))
                .build();
        HttpRequest request = HttpRequest.newBuilder(uri)
                .header(HttpHeaders.AUTHORIZATION, "Bearer " + jwtProvider.createAccessToken(WARMUP_USER_ID, Role.USER))
                .timeout(Duration.ofSeconds(5))
                .GET()
                .build();

        AtomicLong ok = new AtomicLong();
        AtomicLong failed = new AtomicLong();
        long startedAt = System.nanoTime();
        long deadline = startedAt + properties.duration().toNanos();
        ExecutorService workers = Executors.newFixedThreadPool(properties.concurrency());
        for (int i = 0; i < properties.concurrency(); i++) {
            workers.execute(() -> {
                while (System.nanoTime() < deadline && !Thread.currentThread().isInterrupted()) {
                    try {
                        int status = client.send(request, HttpResponse.BodyHandlers.discarding()).statusCode();
                        if (status == 200) {
                            ok.incrementAndGet();
                            continue;
                        }
                        failed.incrementAndGet();
                        Thread.sleep(FAILURE_BACKOFF.toMillis());
                    } catch (IOException e) {
                        failed.incrementAndGet();
                    } catch (InterruptedException e) {
                        Thread.currentThread().interrupt();
                    }
                }
            });
        }
        workers.shutdown();
        try {
            if (!workers.awaitTermination(properties.duration().toMillis() + 10_000, TimeUnit.MILLISECONDS)) {
                workers.shutdownNow();
            }
        } catch (InterruptedException e) {
            workers.shutdownNow();
            Thread.currentThread().interrupt();
        }

        Result result = new Result(ok.get(), failed.get());
        log.info("warm-up finished: path={} ok={} failed={} elapsedMs={}",
                uri.getPath(), result.ok(), result.failed(),
                TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startedAt));
        return result;
    }

    record Result(long ok, long failed) {
    }
}
