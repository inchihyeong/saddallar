package com.ssafy._dollars.domain.order.reconciliation;

import com.ssafy._dollars.domain.order.entity.OrderStatus;

import java.math.BigDecimal;
import java.time.LocalDate;

/**
 * Pure target state derived from a validated cumulative broker snapshot.
 * A null cancelConfirmedQuantity means KIS did not confirm this fact; a future applier must preserve
 * any already-persisted broker cancellation quantity rather than interpreting null as zero.
 */
public record OrderSnapshotInterpretation(
        OrderStatus targetStatus,
        long filledQuantity,
        long filledNotional,
        BigDecimal averageFillPrice,
        long brokerRemainingQuantity,
        Long cancelConfirmedQuantity,
        Long rejectedQuantity,
        LocalDate brokerTradeDate
) {
}
