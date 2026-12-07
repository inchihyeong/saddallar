package com.ssafy._dollars.domain.account.resilience;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Duration;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import org.junit.jupiter.api.Test;

import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;

class KisValidationResilienceExecutorTest {

    @Test
    void recordsOnlyIbUnavailableAsKisCircuitFailure() {
        CircuitBreaker circuitBreaker = circuitBreaker("real");
        KisValidationResilienceExecutor executor = executor(circuitBreaker, bulkhead("real", 2));

        assertBusinessException(executor, "real", ErrorCode.INVALID_IB_CREDENTIALS);
        assertBusinessException(executor, "real", ErrorCode.INVALID_IB_ACCOUNT);
        assertBusinessException(executor, "real", ErrorCode.IB_RATE_LIMITED);
        assertThat(circuitBreaker.getMetrics().getNumberOfFailedCalls()).isZero();

        assertBusinessException(executor, "real", ErrorCode.IB_UNAVAILABLE);
        assertThat(circuitBreaker.getMetrics().getNumberOfFailedCalls()).isEqualTo(1);
    }

    @Test
    void realCircuitOpenDoesNotBlockDemoValidation() {
        CircuitBreaker realCircuitBreaker = circuitBreaker("real");
        realCircuitBreaker.transitionToOpenState();
        KisValidationResilienceExecutor executor = new KisValidationResilienceExecutor(
                realCircuitBreaker,
                bulkhead("real", 1),
                circuitBreaker("demo"),
                bulkhead("demo", 1)
        );
        AtomicInteger realInvocations = new AtomicInteger();
        AtomicInteger demoInvocations = new AtomicInteger();

        assertThatThrownBy(() -> executor.execute("real", () -> {
            realInvocations.incrementAndGet();
            return "unexpected";
        }))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.IB_UNAVAILABLE)
                );
        assertThat(realInvocations).hasValue(0);

        assertThat(executor.execute("demo", () -> {
            demoInvocations.incrementAndGet();
            return "demo";
        })).isEqualTo("demo");
        assertThat(demoInvocations).hasValue(1);
    }

    @Test
    void rejectsWithoutExecutingSecondValidationWhenBulkheadIsFull() throws Exception {
        CircuitBreaker realCircuitBreaker = circuitBreaker("real");
        KisValidationResilienceExecutor executor = executor(realCircuitBreaker, bulkhead("real", 1));
        CountDownLatch started = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        AtomicInteger rejectedValidationInvocations = new AtomicInteger();
        ExecutorService executorService = Executors.newSingleThreadExecutor();

        try {
            Future<String> first = executorService.submit(() -> executor.execute("real", () -> {
                started.countDown();
                await(release);
                return "first";
            }));
            assertThat(started.await(1, TimeUnit.SECONDS)).isTrue();

            assertThatThrownBy(() -> executor.execute("real", () -> {
                rejectedValidationInvocations.incrementAndGet();
                return "second";
            }))
                    .isInstanceOfSatisfying(BusinessException.class, exception ->
                            assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.IB_UNAVAILABLE)
                    );
            assertThat(rejectedValidationInvocations).hasValue(0);
            assertThat(realCircuitBreaker.getMetrics().getNumberOfFailedCalls()).isZero();

            assertThat(executor.execute("demo", () -> "demo")).isEqualTo("demo");

            release.countDown();
            assertThat(first.get(1, TimeUnit.SECONDS)).isEqualTo("first");
        } finally {
            release.countDown();
            executorService.shutdownNow();
        }
    }

    private void assertBusinessException(
            KisValidationResilienceExecutor executor,
            String tradingEnvironment,
            ErrorCode errorCode
    ) {
        assertThatThrownBy(() -> executor.execute(tradingEnvironment, () -> {
            throw new BusinessException(errorCode);
        }))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(errorCode)
                );
    }

    private KisValidationResilienceExecutor executor(CircuitBreaker realCircuitBreaker, Bulkhead realBulkhead) {
        return new KisValidationResilienceExecutor(
                realCircuitBreaker,
                realBulkhead,
                circuitBreaker("demo"),
                bulkhead("demo", 2)
        );
    }

    private CircuitBreaker circuitBreaker(String name) {
        CircuitBreakerConfig config = CircuitBreakerConfig.custom()
                .slidingWindowSize(10)
                .minimumNumberOfCalls(10)
                .recordException(exception -> exception instanceof BusinessException businessException
                        && businessException.getErrorCode() == ErrorCode.IB_UNAVAILABLE)
                .build();
        return CircuitBreaker.of("testKis-" + name, config);
    }

    private Bulkhead bulkhead(String name, int maxConcurrentCalls) {
        BulkheadConfig config = BulkheadConfig.custom()
                .maxConcurrentCalls(maxConcurrentCalls)
                .maxWaitDuration(Duration.ZERO)
                .build();
        return Bulkhead.of("testKis-" + name, config);
    }

    private void await(CountDownLatch latch) {
        try {
            if (!latch.await(1, TimeUnit.SECONDS)) {
                throw new AssertionError("test synchronization timed out");
            }
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new AssertionError("test thread interrupted", exception);
        }
    }
}
