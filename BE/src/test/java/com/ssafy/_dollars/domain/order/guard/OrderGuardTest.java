package com.ssafy._dollars.domain.order.guard;

import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.LocalDateTime;
import java.util.List;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.entity.TradeEnvironment;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

class OrderGuardTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 23, 1, 0);
    private static final long LIMIT = 1_000_000L;

    @Test
    @DisplayName("한도 이내면 통과한다")
    void allowsOrderWithinLimit() {
        assertThatCode(() -> guard(true, LIMIT).check(approval(LIMIT, null))).doesNotThrowAnyException();
    }

    @Test
    @DisplayName("한도를 넘으면 막는다")
    void blocksOrderOverLimit() {
        assertThatThrownBy(() -> guard(true, LIMIT).check(approval(LIMIT + 1, null)))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_AMOUNT_LIMIT_EXCEEDED);
    }

    @Test
    @DisplayName("시장가 주문은 최악의 경우 금액으로 잰다")
    void usesWorstCaseAmountWhenPresent() {
        // 예상 금액은 한도 이내지만, 최악의 경우 금액은 한도를 넘는다.
        assertThatThrownBy(() -> guard(true, LIMIT).check(approval(LIMIT - 1, LIMIT + 1)))
                .isInstanceOf(BusinessException.class);
    }

    @Test
    @DisplayName("금액을 알 수 없으면 통과시키지 않는다")
    void blocksOrderWithUnknownAmount() {
        assertThatThrownBy(() -> guard(true, LIMIT).check(approval(null, null)))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_AMOUNT_UNKNOWN);
    }

    @Test
    @DisplayName("스위치를 내리면 금액과 상관없이 모두 막는다")
    void blocksEveryOrderWhenSwitchedOff() {
        assertThatThrownBy(() -> guard(false, LIMIT).check(approval(1L, null)))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_BLOCKED);
    }

    @Test
    @DisplayName("한도를 0 으로 두면 금액을 보지 않는다")
    void skipsAmountCheckWhenLimitIsZero() {
        assertThatCode(() -> guard(true, 0).check(approval(null, null))).doesNotThrowAnyException();
    }

    private static OrderGuard guard(boolean enabled, long maxAmount) {
        return new OrderGuard(new OrderGuardProperties(enabled, maxAmount));
    }

    private static OrderApproval approval(Long estimatedAmount, Long worstCaseAmount) {
        return OrderApproval.builder()
                .approvalId("ord_x")
                .userId(1L)
                .chatId(10L)
                .messageId(100L)
                .environment(TradeEnvironment.REAL)
                .symbol("005930")
                .stockName("삼성전자")
                .side(OrderSide.BUY)
                .quantity(3)
                .orderType(OrderType.LIMIT)
                .price(70000L)
                .estimatedAmount(estimatedAmount)
                .estimate(false)
                .referencePrice(70000L)
                .worstCaseAmount(worstCaseAmount)
                .warnings(List.of())
                .expiresAt(NOW.plusMinutes(5))
                .build();
    }
}
