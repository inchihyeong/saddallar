package com.ssafy._dollars.domain.order.dto.request;

import java.util.Arrays;
import java.util.Set;

import com.ssafy._dollars.domain.order.dto.response.OrderHistoryStatus;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

public enum OrderHistoryFilter {
    PENDING(Set.of(OrderHistoryStatus.PENDING, OrderHistoryStatus.PARTIAL)),
    FILLED(Set.of(OrderHistoryStatus.FILLED)),
    FAILED(Set.of(OrderHistoryStatus.REJECTED, OrderHistoryStatus.CANCELLED)),
    ALL(Set.of(OrderHistoryStatus.values()));

    private final Set<OrderHistoryStatus> statuses;

    OrderHistoryFilter(Set<OrderHistoryStatus> statuses) {
        this.statuses = statuses;
    }

    public boolean includes(OrderHistoryStatus status) {
        return statuses.contains(status);
    }

    public static OrderHistoryFilter from(String value) {
        return Arrays.stream(values())
                .filter(filter -> filter.name().equals(value))
                .findFirst()
                .orElseThrow(() -> new BusinessException(ErrorCode.INVALID_INPUT));
    }
}
