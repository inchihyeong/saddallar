package com.ssafy._dollars.domain.account.coordination;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.AppenderBase;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;

class LocalTokenRefreshSingleFlightTest {

    private static final long WAIT_SECONDS = 5;
    private static final String JOIN_EVENT = "token_refresh_local_join";
    private static final int FOLLOWERS = 19;

    @Test
    void sameUserSharesOneInFlightAction() throws Exception {
        LocalTokenRefreshSingleFlight singleFlight = new LocalTokenRefreshSingleFlight();
        ExecutorService pool = Executors.newFixedThreadPool(FOLLOWERS + 1);
        CountDownLatch started = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        AtomicInteger calls = new AtomicInteger();
        Logger logger = (Logger) LoggerFactory.getLogger(LocalTokenRefreshSingleFlight.class);
        Level originalLevel = logger.getLevel();
        JoinCounter joins = new JoinCounter();
        joins.start();
        logger.setLevel(Level.DEBUG);
        logger.addAppender(joins);
        try {
            List<Future<String>> futures = new ArrayList<>();
            futures.add(pool.submit(() -> singleFlight.execute(42L, () -> {
                calls.incrementAndGet();
                started.countDown();
                await(release);
                return "same-token";
            })));
            assertThat(started.await(WAIT_SECONDS, TimeUnit.SECONDS)).isTrue();
            for (int i = 0; i < FOLLOWERS; i++) {
                futures.add(pool.submit(() -> singleFlight.execute(42L, () -> {
                    calls.incrementAndGet();
                    return "unexpected";
                })));
            }
            awaitJoined(joins);
            release.countDown();
            for (Future<String> future : futures) {
                assertThat(future.get(WAIT_SECONDS, TimeUnit.SECONDS)).isEqualTo("same-token");
            }
            assertThat(calls).hasValue(1);
            assertThat(singleFlight.inFlightCount()).isZero();
        } finally {
            release.countDown();
            logger.detachAppender(joins);
            logger.setLevel(originalLevel);
            joins.stop();
            pool.shutdownNow();
        }
    }

    @Test
    void differentUsersDoNotShareFlight() throws Exception {
        LocalTokenRefreshSingleFlight singleFlight = new LocalTokenRefreshSingleFlight();
        ExecutorService pool = Executors.newFixedThreadPool(2);
        CountDownLatch entered = new CountDownLatch(2);
        CountDownLatch release = new CountDownLatch(1);
        try {
            Future<String> first = pool.submit(() -> singleFlight.execute(100L, () -> {
                entered.countDown();
                await(release);
                return "one";
            }));
            Future<String> second = pool.submit(() -> singleFlight.execute(200L, () -> {
                entered.countDown();
                await(release);
                return "two";
            }));
            assertThat(entered.await(WAIT_SECONDS, TimeUnit.SECONDS)).isTrue();
            release.countDown();
            assertThat(first.get(WAIT_SECONDS, TimeUnit.SECONDS)).isEqualTo("one");
            assertThat(second.get(WAIT_SECONDS, TimeUnit.SECONDS)).isEqualTo("two");
        } finally {
            release.countDown();
            pool.shutdownNow();
        }
    }

    @Test
    void failedFlightIsRemovedAndCanBeRetried() throws Exception {
        LocalTokenRefreshSingleFlight singleFlight = new LocalTokenRefreshSingleFlight();
        assertThatThrownBy(() -> singleFlight.execute(42L, () -> {
            throw new IllegalStateException("failed");
        })).isInstanceOf(IllegalStateException.class);

        assertThat(singleFlight.inFlightCount()).isZero();
        assertThat(singleFlight.execute(42L, () -> "recovered")).isEqualTo("recovered");
    }

    private static void awaitJoined(JoinCounter joins) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(WAIT_SECONDS);
        while (joins.count() < FOLLOWERS) {
            if (System.nanoTime() > deadline) {
                throw new AssertionError(
                        "followers did not join in time: " + joins.count() + "/" + FOLLOWERS
                );
            }
            TimeUnit.MILLISECONDS.sleep(5);
        }
    }

    private static void await(CountDownLatch latch) {
        try {
            if (!latch.await(WAIT_SECONDS, TimeUnit.SECONDS)) {
                throw new AssertionError("test synchronization timed out");
            }
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new AssertionError("test thread interrupted", exception);
        }
    }

    private static final class JoinCounter extends AppenderBase<ILoggingEvent> {

        private final AtomicInteger joined = new AtomicInteger();

        @Override
        protected void append(ILoggingEvent event) {
            boolean isJoin = event.getKeyValuePairs() != null
                    && event.getKeyValuePairs().stream()
                    .anyMatch(pair -> "event".equals(pair.key) && JOIN_EVENT.equals(pair.value));
            if (isJoin) {
                joined.incrementAndGet();
            }
        }

        int count() {
            return joined.get();
        }
    }
}
