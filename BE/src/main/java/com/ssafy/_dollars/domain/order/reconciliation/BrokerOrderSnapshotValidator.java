package com.ssafy._dollars.domain.order.reconciliation;

import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import org.springframework.stereotype.Component;

import java.util.Objects;

/** Pure validation of broker identity and cumulative facts against the immutable query context. */
@Component
public class BrokerOrderSnapshotValidator {

    public SnapshotValidationResult validate(ReconciliationContext context, BrokerOrderSnapshot snapshot) {
        if (context == null || snapshot == null) {
            return new SnapshotValidationResult.InvalidSnapshot("SNAPSHOT_OR_CONTEXT_MISSING", "snapshot");
        }
        if (snapshot.externalOrderId() == null || snapshot.externalOrderId().isBlank()) {
            return new SnapshotValidationResult.InvalidSnapshot("REQUIRED_FIELD_MISSING", "externalOrderId");
        }
        if (!Objects.equals(context.externalOrderId(), snapshot.externalOrderId())) {
            return discrepancy("EXTERNAL_ORDER_ID_MISMATCH", "externalOrderId",
                    context.externalOrderId(), snapshot.externalOrderId());
        }
        if (!Objects.equals(context.accountId(), snapshot.accountId())) {
            return discrepancy("ACCOUNT_SCOPE_MISMATCH", "accountId", context.accountId(), snapshot.accountId());
        }
        if (!Objects.equals(context.brokerCode(), snapshot.brokerCode())) {
            return discrepancy("BROKER_MISMATCH", "brokerCode", context.brokerCode(), snapshot.brokerCode());
        }
        if (!Objects.equals(context.environment(), snapshot.environment())) {
            return discrepancy("ENVIRONMENT_MISMATCH", "environment", context.environment(), snapshot.environment());
        }
        if (snapshot.originalExternalOrderId() != null) {
            return new SnapshotValidationResult.Unsupported("UNSUPPORTED_CORRECTION");
        }
        if (snapshot.tradeDate() == null) {
            return new SnapshotValidationResult.InvalidSnapshot("REQUIRED_FIELD_MISSING", "tradeDate");
        }
        if (context.queryTradeDate() != null && !context.queryTradeDate().equals(snapshot.tradeDate())) {
            return discrepancy("QUERY_TRADE_DATE_MISMATCH", "tradeDate",
                    context.queryTradeDate(), snapshot.tradeDate());
        }
        if (context.brokerTradeDate() != null && !context.brokerTradeDate().equals(snapshot.tradeDate())) {
            return discrepancy("BROKER_TRADE_DATE_MISMATCH", "tradeDate",
                    context.brokerTradeDate(), snapshot.tradeDate());
        }
        if (!Objects.equals(context.symbol(), snapshot.symbol())) {
            return discrepancy("SYMBOL_MISMATCH", "symbol", context.symbol(), snapshot.symbol());
        }
        if (context.side() != snapshot.side()) {
            return discrepancy("SIDE_MISMATCH", "side", context.side(), snapshot.side());
        }
        if (!Objects.equals(context.requestedQuantity(), snapshot.orderedQuantity())) {
            return discrepancy("ORDER_QUANTITY_MISMATCH", "orderedQuantity",
                    context.requestedQuantity(), snapshot.orderedQuantity());
        }
        if (snapshot.orderType() != null && context.orderType() != snapshot.orderType()) {
            return discrepancy("ORDER_TYPE_MISMATCH", "orderType", context.orderType(), snapshot.orderType());
        }
        if (context.orderType() == OrderType.LIMIT && context.requestedPrice() != null
                && !Objects.equals(context.requestedPrice(), snapshot.orderedPrice())) {
            return discrepancy("ORDER_PRICE_MISMATCH", "orderedPrice",
                    context.requestedPrice(), snapshot.orderedPrice());
        }

        Long effectiveCanceled = snapshot.cancelConfirmedQuantity() != null
                ? snapshot.cancelConfirmedQuantity()
                : context.currentBrokerCanceledQuantity();
        if (context.currentBrokerCanceledQuantity() != null && context.currentBrokerCanceledQuantity() > 0
                && snapshot.cancelConfirmedQuantity() == null
                && snapshot.cancellationState() == BrokerCancellationState.NOT_CANCELED) {
            return discrepancy("CANCELED_FACT_CONFLICT", "cancellationState",
                    "previously-canceled", BrokerCancellationState.NOT_CANCELED);
        }

        SnapshotValidationResult facts = validateCumulativeFacts(
                snapshot, context.requestedQuantity(), effectiveCanceled);
        if (!(facts instanceof SnapshotValidationResult.Valid)) {
            return facts;
        }
        long currentFilled = context.currentFilledQuantity();
        long brokerFilled = snapshot.totalFilledQuantity();
        if (context.currentStatus() == OrderStatus.CANCELED && brokerFilled == context.requestedQuantity()) {
            return discrepancy("CANCELED_FACT_CONFLICT", "totalFilledQuantity",
                    context.currentFilledQuantity(), brokerFilled);
        }
        Long currentCanceled = context.currentBrokerCanceledQuantity();
        Long brokerCanceled = snapshot.cancelConfirmedQuantity();
        if (currentCanceled != null && brokerCanceled != null && brokerCanceled < currentCanceled) {
            return discrepancy("CANCELED_QUANTITY_REGRESSION", "cancelConfirmedQuantity",
                    currentCanceled, brokerCanceled);
        }
        if (brokerFilled < currentFilled) {
            return discrepancy("FILLED_QUANTITY_REGRESSION", "totalFilledQuantity", currentFilled, brokerFilled);
        }
        if (brokerFilled == currentFilled) {
            if (!Objects.equals(context.currentFilledNotional(), snapshot.totalFilledAmount())) {
                return discrepancy("FILLED_NOTIONAL_CHANGED", "totalFilledAmount",
                        context.currentFilledNotional(), snapshot.totalFilledAmount());
            }
            if (context.currentAverageFillPrice() != null && snapshot.averageFillPrice() != null
                    && context.currentAverageFillPrice().compareTo(snapshot.averageFillPrice()) != 0) {
                return discrepancy("AVERAGE_FILL_PRICE_CHANGED", "averageFillPrice",
                        context.currentAverageFillPrice().toPlainString(), snapshot.averageFillPrice().toPlainString());
            }
        } else if (snapshot.totalFilledAmount() < context.currentFilledNotional()) {
            return discrepancy("FILLED_NOTIONAL_REGRESSION", "totalFilledAmount",
                    context.currentFilledNotional(), snapshot.totalFilledAmount());
        }
        return new SnapshotValidationResult.Valid(snapshot);
    }

    private static SnapshotValidationResult validateCumulativeFacts(
            BrokerOrderSnapshot snapshot, long requested, Long effectiveCanceled
    ) {
        if (requested <= 0) {
            return new SnapshotValidationResult.InvalidSnapshot("INVALID_REQUESTED_QUANTITY", "requestedQuantity");
        }
        if (snapshot.orderedQuantity() == null || snapshot.orderedPrice() == null
                || snapshot.totalFilledQuantity() == null || snapshot.totalFilledAmount() == null
                || snapshot.brokerRemainingQuantity() == null || snapshot.cancellationState() == null) {
            return new SnapshotValidationResult.InvalidSnapshot("REQUIRED_FIELD_MISSING", "cumulativeFacts");
        }
        if (snapshot.orderedQuantity() < 0 || snapshot.orderedPrice() < 0
                || snapshot.totalFilledQuantity() < 0 || snapshot.totalFilledAmount() < 0
                || snapshot.brokerRemainingQuantity() < 0
                || (snapshot.cancelConfirmedQuantity() != null && snapshot.cancelConfirmedQuantity() < 0)
                || (effectiveCanceled != null && effectiveCanceled < 0)
                || (snapshot.rejectedQuantity() != null && snapshot.rejectedQuantity() < 0)) {
            return new SnapshotValidationResult.InvalidSnapshot("NEGATIVE_CUMULATIVE_VALUE", "cumulativeFacts");
        }
        if (snapshot.totalFilledQuantity() > requested || snapshot.brokerRemainingQuantity() > requested) {
            return new SnapshotValidationResult.InvalidSnapshot("QUANTITY_EXCEEDS_ORDER", "cumulativeFacts");
        }
        if (snapshot.totalFilledQuantity() == 0 && snapshot.totalFilledAmount() != 0) {
            return new SnapshotValidationResult.InvalidSnapshot("AMOUNT_WITHOUT_FILL", "totalFilledAmount");
        }
        if (snapshot.averageFillPrice() != null && snapshot.averageFillPrice().signum() < 0) {
            return new SnapshotValidationResult.InvalidSnapshot("NEGATIVE_AVERAGE_PRICE", "averageFillPrice");
        }
        if (effectiveCanceled != null
                && exceeds(requested, snapshot.totalFilledQuantity(), effectiveCanceled)) {
            if (snapshot.cancelConfirmedQuantity() == null) {
                return discrepancy("CANCELED_FACT_CONFLICT", "cumulativeFacts", requested,
                        quantityFacts(snapshot.totalFilledQuantity(), effectiveCanceled, null));
            }
            return new SnapshotValidationResult.InvalidSnapshot("FILLED_AND_CANCELED_EXCEED_ORDER", "cancelConfirmedQuantity");
        }
        if (effectiveCanceled == null) {
            if (exceeds(requested, snapshot.totalFilledQuantity(), snapshot.brokerRemainingQuantity())) {
                return new SnapshotValidationResult.InvalidSnapshot(
                        "CUMULATIVE_QUANTITIES_EXCEED_ORDER", "cumulativeFacts");
            }
        } else if (exceeds(requested, snapshot.totalFilledQuantity(), effectiveCanceled,
                snapshot.brokerRemainingQuantity())) {
            String code = snapshot.cancelConfirmedQuantity() == null
                    ? "CANCELED_FACT_CONFLICT"
                    : "CUMULATIVE_QUANTITY_CONFLICT";
            return discrepancy(code, "cumulativeFacts", requested,
                    quantityFacts(snapshot.totalFilledQuantity(), effectiveCanceled,
                            snapshot.brokerRemainingQuantity()));
        }
        Long canceled = snapshot.cancelConfirmedQuantity();
        if (snapshot.cancellationState() == BrokerCancellationState.NOT_CANCELED && canceled != null && canceled > 0) {
            return new SnapshotValidationResult.InvalidSnapshot("CONTRADICTORY_CANCELLATION_FACTS", "cancellationState");
        }
        return new SnapshotValidationResult.Valid(snapshot);
    }

    private static String quantityFacts(long filled, Long canceled, Long remaining) {
        return "filled=" + filled + ",canceled=" + canceled
                + (remaining == null ? "" : ",remaining=" + remaining);
    }

    private static boolean exceeds(long maximum, long... values) {
        long total = 0L;
        for (long value : values) {
            if (value > maximum - total) {
                return true;
            }
            total += value;
        }
        return false;
    }

    private static SnapshotValidationResult discrepancy(String code, String field, Object expected, Object actual) {
        return new SnapshotValidationResult.Discrepancy(new SnapshotDiscrepancyEvidence(
                code, field, String.valueOf(expected), String.valueOf(actual)));
    }
}
