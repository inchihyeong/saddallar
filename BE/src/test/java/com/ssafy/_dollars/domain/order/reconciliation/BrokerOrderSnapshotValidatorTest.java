package com.ssafy._dollars.domain.order.reconciliation;

import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;

import static org.assertj.core.api.Assertions.assertThat;

class BrokerOrderSnapshotValidatorTest {

    private final BrokerOrderSnapshotValidator validator = new BrokerOrderSnapshotValidator();

    @Test
    void validatesExactBrokerOrderIdentity() {
        assertThat(validator.validate(context(), snapshot()).getClass()).isEqualTo(SnapshotValidationResult.Valid.class);
        assertDiscrepancy("EXTERNAL_ORDER_ID_MISMATCH", context(), snapshot("different", "005930", OrderSide.BUY, 10, date()));
        assertDiscrepancy("SYMBOL_MISMATCH", context(), snapshot("0000001234", "000660", OrderSide.BUY, 10, date()));
        assertDiscrepancy("SIDE_MISMATCH", context(), snapshot("0000001234", "005930", OrderSide.SELL, 10, date()));
        assertDiscrepancy("ORDER_QUANTITY_MISMATCH", context(), snapshot("0000001234", "005930", OrderSide.BUY, 11, date()));
        assertDiscrepancy("QUERY_TRADE_DATE_MISMATCH", context(), snapshot("0000001234", "005930", OrderSide.BUY, 10,
                LocalDate.of(2026, 9, 21)));
    }

    @Test
    void detectsBrokerCumulativeRegressionAndSameQuantityMonetaryChange() {
        ReconciliationContext progressed = new ReconciliationContext(41L, 7, "real", "KIS", date(), date(),
                "0000001234", "005930", OrderSide.BUY, OrderType.LIMIT, 10L, 70_000L,
                OrderStatus.PARTIALLY_FILLED, 4L, 280_000L, new BigDecimal("70000.0"), null);

        var regression = validator.validate(progressed, snapshot(3, 210_000, 7, "70000.0"));
        var notionalChanged = validator.validate(progressed, snapshot(4, 280_001, 6, "70000.25"));
        var scaleOnlyDifference = validator.validate(progressed, snapshot(4, 280_000, 6, "70000.00"));

        assertThat(regression).isInstanceOf(SnapshotValidationResult.Discrepancy.class)
                .extracting(result -> ((SnapshotValidationResult.Discrepancy) result).evidence().code())
                .isEqualTo("FILLED_QUANTITY_REGRESSION");
        assertThat(notionalChanged).isInstanceOf(SnapshotValidationResult.Discrepancy.class)
                .extracting(result -> ((SnapshotValidationResult.Discrepancy) result).evidence().code())
                .isEqualTo("FILLED_NOTIONAL_CHANGED");
        assertThat(scaleOnlyDifference).isInstanceOf(SnapshotValidationResult.Valid.class);
    }

    @Test
    void correctionIdentityIsUnsupportedRatherThanMerged() {
        BrokerOrderSnapshot correction = new BrokerOrderSnapshot("KIS", "real", 7,
                "0000001234", "0000001111", date(), "06010", "005930", OrderSide.BUY,
                OrderType.LIMIT, 10L, 70_000L, 0L, 0L, null, 10L, null, null,
                BrokerCancellationState.NOT_CANCELED, "KRX", Instant.EPOCH);

        assertThat(validator.validate(context(), correction))
                .isEqualTo(new SnapshotValidationResult.Unsupported("UNSUPPORTED_CORRECTION"));
    }

    @Test
    void rejectsInternallyContradictoryCumulativeQuantities() {
        BrokerOrderSnapshot impossible = new BrokerOrderSnapshot("KIS", "real", 7,
                "0000001234", null, date(), "06010", "005930", OrderSide.BUY,
                OrderType.LIMIT, 10L, 70_000L, 8L, 560_000L, new BigDecimal("70000"),
                3L, null, null, BrokerCancellationState.NOT_CANCELED, "KRX", Instant.EPOCH);

        assertThat(validator.validate(context(), impossible))
                .isEqualTo(new SnapshotValidationResult.InvalidSnapshot("CUMULATIVE_QUANTITIES_EXCEED_ORDER", "cumulativeFacts"));
    }

    @Test
    void validatesCumulativeFactsUsingPreviouslyConfirmedCancellationWhenSnapshotOmitsIt() {
        var invalidPreservedFact = validator.validate(
                context(OrderStatus.PARTIALLY_FILLED, 3L, 210_000L, 2L),
                snapshotWithFacts(3L, 210_000L, 7L, null, BrokerCancellationState.UNKNOWN));
        assertThat(invalidPreservedFact).isInstanceOf(SnapshotValidationResult.Discrepancy.class)
                .extracting(result -> ((SnapshotValidationResult.Discrepancy) result).evidence().code())
                .isEqualTo("CANCELED_FACT_CONFLICT");

        ReconciliationContext preservedCancellation = context(OrderStatus.PARTIALLY_FILLED, 3L, 210_000L, 7L);
        BrokerOrderSnapshot validPreservedFact = snapshotWithFacts(
                3L, 210_000L, 0L, null, BrokerCancellationState.CANCELED);
        assertThat(validator.validate(preservedCancellation, validPreservedFact))
                .isInstanceOf(SnapshotValidationResult.Valid.class);
        var preservedInterpretation = new OrderSnapshotInterpreter(
                validator, new OrderSnapshotTransitionValidator()).interpret(preservedCancellation, validPreservedFact);
        assertThat(preservedInterpretation).isInstanceOf(OrderSnapshotInterpretationResult.Interpreted.class);
        var canceled = ((OrderSnapshotInterpretationResult.Interpreted) preservedInterpretation).interpretation();
        assertThat(canceled.targetStatus()).isEqualTo(OrderStatus.CANCELED);
        assertThat(canceled.cancelConfirmedQuantity()).isNull();

        var cancellationStateConflict = validator.validate(
                context(OrderStatus.CANCELED, 3L, 210_000L, 7L),
                snapshotWithFacts(3L, 210_000L, 0L, null, BrokerCancellationState.NOT_CANCELED));
        assertThat(cancellationStateConflict).isInstanceOf(SnapshotValidationResult.Discrepancy.class)
                .extracting(result -> ((SnapshotValidationResult.Discrepancy) result).evidence().code())
                .isEqualTo("CANCELED_FACT_CONFLICT");
    }

    @Test
    void preservedCancellationBlocksUnconfirmedFullFillAndBothUnknownRemainUnknown() {
        ReconciliationContext canceledOrder = context(OrderStatus.CANCELED, 3L, 210_000L, 7L);
        BrokerOrderSnapshot fullFillWithoutCancellationCorrection = snapshotWithFacts(
                10L, 700_500L, 0L, null, BrokerCancellationState.UNKNOWN);
        var fullFill = validator.validate(canceledOrder, fullFillWithoutCancellationCorrection);
        assertThat(fullFill).isInstanceOf(SnapshotValidationResult.Discrepancy.class)
                .extracting(result -> ((SnapshotValidationResult.Discrepancy) result).evidence().code())
                .isEqualTo("CANCELED_FACT_CONFLICT");

        ReconciliationContext unknownCancellation = context(OrderStatus.SUBMITTED, 0L, 0L, null);
        BrokerOrderSnapshot partialWithoutCancellationFact = snapshotWithFacts(
                3L, 210_000L, 7L, null, BrokerCancellationState.UNKNOWN);
        assertThat(validator.validate(unknownCancellation, partialWithoutCancellationFact))
                .isInstanceOf(SnapshotValidationResult.Valid.class);
        var interpreted = new OrderSnapshotInterpreter(validator, new OrderSnapshotTransitionValidator())
                .interpret(unknownCancellation, partialWithoutCancellationFact);
        assertThat(interpreted).isInstanceOf(OrderSnapshotInterpretationResult.Interpreted.class);
        var partial = ((OrderSnapshotInterpretationResult.Interpreted) interpreted).interpretation();
        assertThat(partial.targetStatus()).isEqualTo(OrderStatus.PARTIALLY_FILLED);
        assertThat(partial.cancelConfirmedQuantity()).isNull();
    }

    private void assertDiscrepancy(String code, ReconciliationContext context, BrokerOrderSnapshot snapshot) {
        var result = validator.validate(context, snapshot);
        assertThat(result).isInstanceOf(SnapshotValidationResult.Discrepancy.class);
        assertThat(((SnapshotValidationResult.Discrepancy) result).evidence().code()).isEqualTo(code);
    }

    private static ReconciliationContext context() {
        return context(OrderStatus.SUBMITTED, 0L, 0L, null);
    }

    private static ReconciliationContext context(
            OrderStatus status, long filled, long notional, Long canceled
    ) {
        return new ReconciliationContext(41L, 7, "real", "KIS", date(), null, "0000001234", "005930",
                OrderSide.BUY, OrderType.LIMIT, 10L, 70_000L, status, filled, notional,
                filled == 0 ? null : new BigDecimal("70000"), canceled);
    }

    private static BrokerOrderSnapshot snapshot() {
        return snapshot(0, 0, 10, null);
    }

    private static BrokerOrderSnapshot snapshot(long filled, long amount, long remaining, String average) {
        return snapshot("0000001234", "005930", OrderSide.BUY, 10, date(), filled, amount, remaining, average);
    }

    private static BrokerOrderSnapshot snapshot(
            String orderId, String symbol, OrderSide side, long quantity, LocalDate tradeDate
    ) {
        return snapshot(orderId, symbol, side, quantity, tradeDate, 0L, 0L, quantity, null);
    }

    private static BrokerOrderSnapshot snapshot(
            String orderId, String symbol, OrderSide side, long quantity, LocalDate tradeDate,
            long filled, long amount, long remaining, String average
    ) {
        return new BrokerOrderSnapshot("KIS", "real", 7, orderId, null, tradeDate, "06010", symbol, side,
                OrderType.LIMIT, quantity, 70_000L, filled, amount,
                average == null ? null : new BigDecimal(average), remaining, null, null,
                BrokerCancellationState.NOT_CANCELED, "KRX", Instant.EPOCH);
    }

    private static BrokerOrderSnapshot snapshotWithFacts(
            long filled,
            long amount,
            long remaining,
            Long canceled,
            BrokerCancellationState cancellationState
    ) {
        return new BrokerOrderSnapshot("KIS", "real", 7, "0000001234", null, date(), "06010", "005930",
                OrderSide.BUY, OrderType.LIMIT, 10L, 70_000L, filled, amount,
                filled == 0 ? null : new BigDecimal("70000"), remaining, canceled, null,
                cancellationState, "KRX", Instant.EPOCH);
    }

    private static LocalDate date() {
        return LocalDate.of(2026, 9, 22);
    }
}
