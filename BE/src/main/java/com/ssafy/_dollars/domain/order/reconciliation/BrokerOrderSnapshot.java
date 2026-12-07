package com.ssafy._dollars.domain.order.reconciliation;

import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;

/** Normalized cumulative facts returned by KIS; it deliberately contains no credentials or raw response. */
public record BrokerOrderSnapshot(
        String brokerCode,
        String environment,
        Integer accountId,
        String externalOrderId,
        String originalExternalOrderId,
        LocalDate tradeDate,
        String orderBranchCode,
        String symbol,
        OrderSide side,
        OrderType orderType,
        Long orderedQuantity,
        Long orderedPrice,
        Long totalFilledQuantity,
        Long totalFilledAmount,
        BigDecimal averageFillPrice,
        Long brokerRemainingQuantity,
        Long cancelConfirmedQuantity,
        Long rejectedQuantity,
        BrokerCancellationState cancellationState,
        String exchangeCode,
        Instant retrievedAt
) {
}
