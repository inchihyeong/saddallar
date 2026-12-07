package com.ssafy._dollars.domain.order.reconciliation;

import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;

import static org.assertj.core.api.Assertions.assertThat;

class OrderSnapshotTransitionValidatorTest {

    private final OrderSnapshotTransitionValidator validator = new OrderSnapshotTransitionValidator();

    @Test
    void allowsOnlyExplicitlySupportedCurrentStateTransitions() {
        assertAllowed(OrderStatus.SUBMITTING, OrderStatus.SUBMITTED);
        assertAllowed(OrderStatus.SUBMITTING, OrderStatus.PARTIALLY_FILLED);
        assertAllowed(OrderStatus.SUBMITTING, OrderStatus.FILLED);
        assertAllowed(OrderStatus.SUBMITTING, OrderStatus.CANCELED);
        assertAllowed(OrderStatus.UNKNOWN, OrderStatus.SUBMITTED);
        assertAllowed(OrderStatus.UNKNOWN, OrderStatus.PARTIALLY_FILLED);
        assertAllowed(OrderStatus.UNKNOWN, OrderStatus.FILLED);
        assertAllowed(OrderStatus.UNKNOWN, OrderStatus.CANCELED);
        assertAllowed(OrderStatus.SUBMITTED, OrderStatus.SUBMITTED);
        assertAllowed(OrderStatus.SUBMITTED, OrderStatus.PARTIALLY_FILLED);
        assertAllowed(OrderStatus.SUBMITTED, OrderStatus.FILLED);
        assertAllowed(OrderStatus.SUBMITTED, OrderStatus.CANCELED);
        assertAllowed(OrderStatus.PARTIALLY_FILLED, OrderStatus.PARTIALLY_FILLED);
        assertAllowed(OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED);
        assertAllowed(OrderStatus.PARTIALLY_FILLED, OrderStatus.CANCELED);
        assertAllowed(OrderStatus.FILLED, OrderStatus.FILLED);
        assertAllowed(OrderStatus.CANCELED, OrderStatus.CANCELED);
    }

    @Test
    void rejectsRegressionsTerminalCorrectionsAndLocalFinalStates() {
        assertRejected(OrderStatus.PARTIALLY_FILLED, OrderStatus.SUBMITTED, "STATE_REGRESSION");
        assertRejected(OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED, "STATE_REGRESSION");
        assertRejected(OrderStatus.FILLED, OrderStatus.CANCELED, "STATE_REGRESSION");
        assertRejected(OrderStatus.CANCELED, OrderStatus.SUBMITTED, "STATE_CORRECTION_UNSUPPORTED");
        assertRejected(OrderStatus.CANCELED, OrderStatus.PARTIALLY_FILLED, "STATE_CORRECTION_UNSUPPORTED");
        assertRejected(OrderStatus.CANCELED, OrderStatus.FILLED, "CANCELED_FACT_CONFLICT");
        assertRejected(OrderStatus.FAILED, OrderStatus.SUBMITTED, "STATE_CORRECTION_UNSUPPORTED");
        assertRejected(OrderStatus.REJECTED, OrderStatus.PARTIALLY_FILLED, "STATE_CORRECTION_UNSUPPORTED");
    }

    @Test
    void validatesCancellationProgressionAndPreservesUnknownCancellationFact() {
        BrokerOrderSnapshotValidator snapshotValidator = new BrokerOrderSnapshotValidator();
        OrderSnapshotInterpreter interpreter = new OrderSnapshotInterpreter(snapshotValidator, validator);

        ReconciliationContext knownCancel = context(OrderStatus.PARTIALLY_FILLED, 3L, 210_000L, 7L);
        BrokerOrderSnapshot coherent = snapshot(3L, 210_000L, 0L, 7L, BrokerCancellationState.CANCELED);
        assertThat(snapshotValidator.validate(knownCancel, coherent)).isInstanceOf(SnapshotValidationResult.Valid.class);
        var coherentResult = interpreter.interpret(knownCancel, coherent);
        assertThat(coherentResult).isInstanceOf(OrderSnapshotInterpretationResult.Interpreted.class);
        var coherentInterpretation = ((OrderSnapshotInterpretationResult.Interpreted) coherentResult).interpretation();
        assertThat(coherentInterpretation.targetStatus()).isEqualTo(OrderStatus.CANCELED);
        assertThat(coherentInterpretation.filledQuantity()).isEqualTo(3L);
        assertThat(coherentInterpretation.cancelConfirmedQuantity()).isEqualTo(7L);

        var cancellationRegression = snapshotValidator.validate(knownCancel,
                snapshot(3L, 210_000L, 2L, 5L, BrokerCancellationState.UNKNOWN));
        assertThat(cancellationRegression).isInstanceOf(SnapshotValidationResult.Discrepancy.class)
                .extracting(result -> ((SnapshotValidationResult.Discrepancy) result).evidence().code())
                .isEqualTo("CANCELED_QUANTITY_REGRESSION");

        var overCanceled = snapshotValidator.validate(context(OrderStatus.SUBMITTED, 0L, 0L, null),
                snapshot(4L, 280_000L, 0L, 7L, BrokerCancellationState.CANCELED));
        assertThat(overCanceled).isEqualTo(new SnapshotValidationResult.InvalidSnapshot(
                "FILLED_AND_CANCELED_EXCEED_ORDER", "cancelConfirmedQuantity"));

        BrokerOrderSnapshot missingCancelFact = snapshot(3L, 210_000L, 0L, null,
                BrokerCancellationState.CANCELED);
        var missingCancelResult = interpreter.interpret(knownCancel, missingCancelFact);
        assertThat(missingCancelResult).isInstanceOf(OrderSnapshotInterpretationResult.Interpreted.class);
        assertThat(((OrderSnapshotInterpretationResult.Interpreted) missingCancelResult)
                .interpretation().cancelConfirmedQuantity()).isNull();
    }

    @Test
    void canceledOrderCannotBeSilentlyCorrectedToFilled() {
        ReconciliationContext context = context(OrderStatus.CANCELED, 3L, 210_000L, 7L);
        BrokerOrderSnapshot fullFill = snapshot(10L, 700_000L, 0L, 0L, BrokerCancellationState.NOT_CANCELED);

        var result = new OrderSnapshotInterpreter(new BrokerOrderSnapshotValidator(), validator)
                .interpret(context, fullFill);

        assertThat(result).isInstanceOf(OrderSnapshotInterpretationResult.Discrepancy.class)
                .extracting(value -> ((OrderSnapshotInterpretationResult.Discrepancy) value).evidence().code())
                .isEqualTo("CANCELED_FACT_CONFLICT");
    }

    private static ReconciliationContext context(
            OrderStatus status, long filled, long notional, Long canceled
    ) {
        return new ReconciliationContext(41L, 7, "real", "KIS", LocalDate.of(2026, 9, 22), null,
                "0000001234", "005930", OrderSide.BUY, OrderType.LIMIT, 10L, 70_000L,
                status, filled, notional, filled == 0 ? null : new BigDecimal("70000"), canceled);
    }

    private static BrokerOrderSnapshot snapshot(
            long filled, long notional, long remaining, Long canceled, BrokerCancellationState cancellationState
    ) {
        return new BrokerOrderSnapshot("KIS", "real", 7, "0000001234", null,
                LocalDate.of(2026, 9, 22), "06010", "005930", OrderSide.BUY, OrderType.LIMIT,
                10L, 70_000L, filled, notional, filled == 0 ? null : new BigDecimal("70000"),
                remaining, canceled, null, cancellationState, "KRX", Instant.EPOCH);
    }

    private void assertAllowed(OrderStatus current, OrderStatus target) {
        assertThat(validator.validate(current, target)).isEmpty();
    }

    private void assertRejected(OrderStatus current, OrderStatus target, String code) {
        assertThat(validator.validate(current, target))
                .get()
                .extracting(SnapshotDiscrepancyEvidence::code)
                .isEqualTo(code);
    }
}
