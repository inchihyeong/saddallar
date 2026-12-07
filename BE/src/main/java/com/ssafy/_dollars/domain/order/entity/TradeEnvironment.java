package com.ssafy._dollars.domain.order.entity;

import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

public enum TradeEnvironment {
    REAL,
    DEMO;

    public static TradeEnvironment from(String value) {
        if (value == null) {
            throw new BusinessException(ErrorCode.INVALID_INPUT);
        }

        return switch (value.trim().toLowerCase()) {
            case "real" -> REAL;
            case "demo" -> DEMO;
            default -> throw new BusinessException(ErrorCode.INVALID_INPUT);
        };
    }

    public String toApiValue() {
        return name().toLowerCase();
    }
}
