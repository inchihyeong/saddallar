package com.ssafy._dollars.domain.account.resilience;

import java.util.Objects;
import java.util.Map;
import java.util.function.Supplier;

import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.stereotype.Component;

import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import lombok.extern.slf4j.Slf4j;

@Component
@Slf4j
public class KisValidationResilienceExecutor {

    private static final String TARGET = "KIS";

    private final Map<String, KisResilienceBoundary> boundaries;

    public KisValidationResilienceExecutor(
            @Qualifier("kisRealValidationCircuitBreaker") CircuitBreaker realCircuitBreaker,
            @Qualifier("kisRealValidationBulkhead") Bulkhead realBulkhead,
            @Qualifier("kisDemoValidationCircuitBreaker") CircuitBreaker demoCircuitBreaker,
            @Qualifier("kisDemoValidationBulkhead") Bulkhead demoBulkhead
    ) {
        this.boundaries = Map.of(
                "real", new KisResilienceBoundary(realCircuitBreaker, realBulkhead),
                "demo", new KisResilienceBoundary(demoCircuitBreaker, demoBulkhead)
        );
    }

    public <T> T execute(String tradingEnvironment, Supplier<T> validation) {
        Objects.requireNonNull(validation, "validation must not be null");
        KisResilienceBoundary boundary = boundaries.get(tradingEnvironment);
        if (boundary == null) {
            throw new BusinessException(ErrorCode.INVALID_IB_ACCOUNT);
        }

        try {
            Supplier<T> bulkheaded = Bulkhead.decorateSupplier(boundary.bulkhead(), validation);
            return CircuitBreaker.decorateSupplier(boundary.circuitBreaker(), bulkheaded).get();
        } catch (CallNotPermittedException exception) {
            logRejection(tradingEnvironment, "CIRCUIT_OPEN");
            throw new BusinessException(ErrorCode.IB_UNAVAILABLE);
        } catch (BulkheadFullException exception) {
            logRejection(tradingEnvironment, "BULKHEAD_FULL");
            throw new BusinessException(ErrorCode.IB_UNAVAILABLE);
        }
    }

    private void logRejection(String tradingEnvironment, String reason) {
        log.atWarn()
                .addKeyValue("event", "kis_validation_rejected")
                .addKeyValue("target", TARGET)
                .addKeyValue("environment", tradingEnvironment)
                .addKeyValue("reason", reason)
                .log("KIS validation rejected");
    }

    private record KisResilienceBoundary(CircuitBreaker circuitBreaker, Bulkhead bulkhead) {

        private KisResilienceBoundary {
            Objects.requireNonNull(circuitBreaker, "circuitBreaker must not be null");
            Objects.requireNonNull(bulkhead, "bulkhead must not be null");
        }
    }
}
