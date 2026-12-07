package com.ssafy._dollars.domain.order.reconciliation;

import com.ssafy._dollars.domain.order.entity.OrderStatus;
import org.springframework.stereotype.Component;

import java.util.Optional;

/** Pure interpreter. It never mutates or persists an Order. */
@Component
public class OrderSnapshotInterpreter {

    private final BrokerOrderSnapshotValidator validator;
    private final OrderSnapshotTransitionValidator transitionValidator;

    public OrderSnapshotInterpreter(
            BrokerOrderSnapshotValidator validator,
            OrderSnapshotTransitionValidator transitionValidator
    ) {
        this.validator = validator;
        this.transitionValidator = transitionValidator;
    }

    public OrderSnapshotInterpretationResult interpret(
            ReconciliationContext context,
            BrokerOrderSnapshot snapshot
    ) {
        SnapshotValidationResult validation = validator.validate(context, snapshot);
        if (validation instanceof SnapshotValidationResult.Discrepancy discrepancy) {
            return new OrderSnapshotInterpretationResult.Discrepancy(discrepancy.evidence());
        }
        if (validation instanceof SnapshotValidationResult.Unsupported unsupported) {
            return new OrderSnapshotInterpretationResult.Unsupported(unsupported.code());
        }
        if (validation instanceof SnapshotValidationResult.InvalidSnapshot invalid) {
            return new OrderSnapshotInterpretationResult.InvalidSnapshot(invalid.code(), invalid.field());
        }

        long requested = context.requestedQuantity();
        long filled = snapshot.totalFilledQuantity();
        long remaining = snapshot.brokerRemainingQuantity();
        long canceled = snapshot.cancelConfirmedQuantity() == null ? 0L : snapshot.cancelConfirmedQuantity();
        long rejected = snapshot.rejectedQuantity() == null ? 0L : snapshot.rejectedQuantity();

        if (rejected > 0) {
            return new OrderSnapshotInterpretationResult.Unsupported("UNCONFIRMED_REJECTION_SEMANTICS");
        }
        if (filled == requested) {
            if (remaining != 0 || canceled > 0 || snapshot.cancellationState() == BrokerCancellationState.CANCELED) {
                return discrepancy("CONTRADICTORY_FILLED_FACTS", "cumulativeFacts", requested, filled + canceled + remaining);
            }
            return interpreted(context, OrderStatus.FILLED, snapshot);
        }
        if (snapshot.cancellationState() == BrokerCancellationState.CANCELED || canceled > 0) {
            if (remaining == 0 && (snapshot.cancellationState() == BrokerCancellationState.CANCELED
                    || filled + canceled == requested)) {
                return interpreted(context, OrderStatus.CANCELED, snapshot);
            }
            if (remaining > 0 && filled + canceled + remaining == requested
                    && snapshot.cancellationState() != BrokerCancellationState.CANCELED) {
                return interpreted(context, OrderStatus.PARTIALLY_FILLED, snapshot);
            }
            return new OrderSnapshotInterpretationResult.Unsupported("INCOMPLETE_CANCELLATION_FACTS");
        }
        if (remaining == 0) {
            return new OrderSnapshotInterpretationResult.Unsupported("ZERO_REMAINING_WITHOUT_FINAL_CAUSE");
        }
        if (filled == 0 && remaining == requested) {
            return interpreted(context, OrderStatus.SUBMITTED, snapshot);
        }
        if (filled > 0 && filled < requested && filled + remaining == requested) {
            return interpreted(context, OrderStatus.PARTIALLY_FILLED, snapshot);
        }
        return new OrderSnapshotInterpretationResult.Unsupported("UNSUPPORTED_CUMULATIVE_STATE");
    }

    private OrderSnapshotInterpretationResult interpreted(
            ReconciliationContext context,
            OrderStatus status,
            BrokerOrderSnapshot snapshot
    ) {
        Optional<SnapshotDiscrepancyEvidence> transition = transitionValidator.validate(context.currentStatus(), status);
        if (transition.isPresent()) {
            return new OrderSnapshotInterpretationResult.Discrepancy(transition.get());
        }
        return new OrderSnapshotInterpretationResult.Interpreted(new OrderSnapshotInterpretation(
                status, snapshot.totalFilledQuantity(), snapshot.totalFilledAmount(), snapshot.averageFillPrice(),
                snapshot.brokerRemainingQuantity(), snapshot.cancelConfirmedQuantity(), snapshot.rejectedQuantity(),
                snapshot.tradeDate()
        ));
    }

    private static OrderSnapshotInterpretationResult discrepancy(String code, String field, Object expected, Object actual) {
        return new OrderSnapshotInterpretationResult.Discrepancy(new SnapshotDiscrepancyEvidence(
                code, field, String.valueOf(expected), String.valueOf(actual)));
    }
}
