package com.ssafy._dollars.domain.order.reconciliation;

import com.ssafy._dollars.domain.order.entity.OrderStatus;
import org.springframework.stereotype.Component;

import java.util.Optional;

/** Explicit, ordinal-independent rules for applying a broker snapshot to the current order state. */
@Component
public class OrderSnapshotTransitionValidator {

    public Optional<SnapshotDiscrepancyEvidence> validate(OrderStatus current, OrderStatus target) {
        if (isAllowed(current, target)) {
            return Optional.empty();
        }

        String code = discrepancyCode(current, target);
        return Optional.of(new SnapshotDiscrepancyEvidence(
                code, "status", current.name(), target.name()));
    }

    private static boolean isAllowed(OrderStatus current, OrderStatus target) {
        return switch (current) {
            case SUBMITTING, UNKNOWN, SUBMITTED -> target == OrderStatus.SUBMITTED
                    || target == OrderStatus.PARTIALLY_FILLED
                    || target == OrderStatus.FILLED
                    || target == OrderStatus.CANCELED;
            case PARTIALLY_FILLED -> target == OrderStatus.PARTIALLY_FILLED
                    || target == OrderStatus.FILLED
                    || target == OrderStatus.CANCELED;
            case FILLED, CANCELED -> target == current;
            case REJECTED, FAILED -> target == current;
        };
    }

    private static String discrepancyCode(OrderStatus current, OrderStatus target) {
        if (current == OrderStatus.CANCELED && target == OrderStatus.FILLED) {
            return "CANCELED_FACT_CONFLICT";
        }
        if ((current == OrderStatus.PARTIALLY_FILLED && target == OrderStatus.SUBMITTED)
                || (current == OrderStatus.FILLED && target != OrderStatus.FILLED)) {
            return "STATE_REGRESSION";
        }
        if (current == OrderStatus.CANCELED || current == OrderStatus.REJECTED || current == OrderStatus.FAILED) {
            return "STATE_CORRECTION_UNSUPPORTED";
        }
        return "STATE_REGRESSION";
    }
}
