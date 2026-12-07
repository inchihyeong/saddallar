package com.ssafy._dollars.domain.order.dto.response;

import java.time.LocalDateTime;
import java.util.List;

import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;

public record OrderHistoryResponse(List<Item> orders) {

    public record Item(
            String orderId,
            String originalOrderId,
            String symbol,
            String name,
            OrderSide side,
            OrderType orderType,
            long orderQty,
            long filledQty,
            long remainQty,
            Long orderPrice,
            Long avgFillPrice,
            long filledAmount,
            OrderHistoryStatus status,
            LocalDateTime orderedAt
    ) {
    }
}
