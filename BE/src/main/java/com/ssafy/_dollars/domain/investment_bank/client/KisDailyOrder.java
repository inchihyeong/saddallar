package com.ssafy._dollars.domain.investment_bank.client;

public record KisDailyOrder(
        String orderNumber,
        String originalOrderNumber,
        String symbol,
        String name,
        String sideCode,
        String orderTypeCode,
        long orderQty,
        long filledQty,
        long remainQty,
        long rejectedQty,
        boolean canceled,
        long orderPrice,
        long avgFillPrice,
        long filledAmount,
        String orderDate,
        String orderTime
) {
}
