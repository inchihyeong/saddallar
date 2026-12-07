package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.investment_bank.client.KisOrderClient;
import com.ssafy._dollars.domain.order.dto.response.OrderExecutionResponse;

public record OrderExecutionReservation(
        OrderExecutionResponse response,
        boolean callRequired,
        String executionId,
        KisOrderClient.KisOrderRequest requestTemplate
) {

    public static OrderExecutionReservation existing(OrderExecutionResponse response) {
        return new OrderExecutionReservation(response, false, response.executionId(), null);
    }
}
