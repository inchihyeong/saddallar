package com.ssafy._dollars.domain.order.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.verifyNoInteractions;

import java.time.LocalDate;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;

import com.ssafy._dollars.domain.order.dto.request.OrderHistoryFilter;
import com.ssafy._dollars.domain.order.dto.response.OrderHistoryResponse;
import com.ssafy._dollars.domain.order.service.OrderHistoryService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ApiResponse;
import com.ssafy._dollars.global.response.ErrorCode;

@ExtendWith(MockitoExtension.class)
class OrderHistoryControllerTest {

    private static final Long USER_ID = 42L;

    @Mock
    OrderHistoryService orderHistoryService;

    @Test
    void passesAuthenticatedUserPeriodAndFilter() {
        OrderHistoryResponse history = new OrderHistoryResponse(List.of());
        given(orderHistoryService.getHistory(USER_ID, 7, OrderHistoryFilter.PENDING)).willReturn(history);

        ResponseEntity<ApiResponse<OrderHistoryResponse>> response =
                new OrderHistoryController(orderHistoryService).getHistory(authentication(), 7, null, null, "PENDING");

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(response.getBody().data()).isSameAs(history);
    }

    @Test
    void rejectsUnknownStatusFilter() {
        OrderHistoryController controller = new OrderHistoryController(orderHistoryService);

        assertThatThrownBy(() -> controller.getHistory(authentication(), 7, null, null, "DONE"))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.INVALID_INPUT);
        verifyNoInteractions(orderHistoryService);
    }

    @Test
    void usesOneDayWhenNothingIsGiven() {
        OrderHistoryResponse history = new OrderHistoryResponse(List.of());
        given(orderHistoryService.getHistory(USER_ID, 1, OrderHistoryFilter.ALL)).willReturn(history);

        assertThat(new OrderHistoryController(orderHistoryService)
                .getHistory(authentication(), null, null, null, "ALL").getBody().data()).isSameAs(history);
    }

    @Test
    void passesDateRange() {
        LocalDate start = LocalDate.of(2026, 4, 1);
        LocalDate end = LocalDate.of(2026, 4, 30);
        OrderHistoryResponse history = new OrderHistoryResponse(List.of());
        given(orderHistoryService.getHistory(USER_ID, start, end, OrderHistoryFilter.FILLED)).willReturn(history);

        assertThat(new OrderHistoryController(orderHistoryService)
                .getHistory(authentication(), null, start, end, "FILLED").getBody().data()).isSameAs(history);
    }

    @Test
    void rejectsHalfRangeOrRangeWithDays() {
        OrderHistoryController controller = new OrderHistoryController(orderHistoryService);
        LocalDate day = LocalDate.of(2026, 4, 1);

        assertThatThrownBy(() -> controller.getHistory(authentication(), null, day, null, "ALL"))
                .isInstanceOf(BusinessException.class);
        assertThatThrownBy(() -> controller.getHistory(authentication(), null, null, day, "ALL"))
                .isInstanceOf(BusinessException.class);
        assertThatThrownBy(() -> controller.getHistory(authentication(), 7, day, day, "ALL"))
                .isInstanceOf(BusinessException.class);
        verifyNoInteractions(orderHistoryService);
    }

    private static UsernamePasswordAuthenticationToken authentication() {
        return new UsernamePasswordAuthenticationToken(
                USER_ID,
                null,
                List.of(new SimpleGrantedAuthority("ROLE_USER"))
        );
    }
}
