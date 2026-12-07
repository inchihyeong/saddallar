package com.ssafy._dollars.domain.order.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.verifyNoInteractions;

import java.math.BigDecimal;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Optional;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import com.ssafy._dollars.domain.order.dto.response.OrderApprovalResponse;
import com.ssafy._dollars.domain.order.entity.ApprovalStatus;
import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.entity.TradeEnvironment;
import com.ssafy._dollars.domain.order.reconciliation.OrderSnapshotInterpretation;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;
import com.ssafy._dollars.domain.order.repository.OrderExecutionRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import com.ssafy._dollars.global.exception.BusinessException;

@ExtendWith(MockitoExtension.class)
class OrderCardStatusServiceTest {

    private static final Long USER_ID = 1L;
    private static final String APPROVAL_ID = "ord_x";
    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 21, 1, 0);
    private static final Instant NOW_INSTANT = NOW.toInstant(ZoneOffset.UTC);

    @Mock OrderApprovalRepository orderApprovalRepository;
    @Mock OrderExecutionRepository orderExecutionRepository;
    @Mock OrderRepository orderRepository;

    private OrderCardStatusService service() {
        return new OrderCardStatusService(orderApprovalRepository, orderExecutionRepository, orderRepository,
                Clock.fixed(NOW_INSTANT, ZoneOffset.UTC));
    }

    @Test
    @DisplayName("증권사는 부르지 않고 대사가 적어 둔 체결 상태를 그대로 돌려준다")
    void readsReconciledStateWithoutCallingTheBroker() {
        OrderApproval approval = approved();
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.of(approval));
        given(orderExecutionRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.of(executing()));
        given(orderRepository.findByOrderApprovalId(approval.getId())).willReturn(Optional.of(partiallyFilled()));

        OrderApprovalResponse response = service().read(USER_ID, APPROVAL_ID);

        assertThat(response.status()).isEqualTo(ApprovalStatus.PARTIALLY_FILLED);
        assertThat(response.filledQty()).isEqualTo(1);
        assertThat(response.filledPrice()).isEqualTo(70000L);
        assertThat(response.orderId()).isEqualTo("0016300100");
    }

    @Test
    @DisplayName("대사한 주문이 아직 없으면 실행 기록만으로 답한다")
    void answersFromExecutionBeforeReconciliation() {
        OrderApproval approval = approved();
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.of(approval));
        given(orderExecutionRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.of(executing()));
        given(orderRepository.findByOrderApprovalId(approval.getId())).willReturn(Optional.empty());

        assertThat(service().read(USER_ID, APPROVAL_ID).status()).isEqualTo(ApprovalStatus.SUBMITTED);
    }

    @Test
    @DisplayName("남의 주문은 찾을 수 없다고 답한다")
    void refusesAnotherUsersApproval() {
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.of(approved()));

        assertThatThrownBy(() -> service().read(99L, APPROVAL_ID)).isInstanceOf(BusinessException.class);
        verifyNoInteractions(orderExecutionRepository, orderRepository);
    }

    private static OrderApproval approved() {
        OrderApproval approval = OrderApproval.builder()
                .approvalId(APPROVAL_ID)
                .userId(USER_ID)
                .chatId(10L)
                .messageId(100L)
                .environment(TradeEnvironment.DEMO)
                .symbol("005930")
                .stockName("삼성전자")
                .side(OrderSide.BUY)
                .quantity(3)
                .orderType(OrderType.LIMIT)
                .price(70000L)
                .estimatedAmount(210000L)
                .estimate(false)
                .referencePrice(70000L)
                .warnings(List.of())
                .expiresAt(NOW.plusMinutes(5))
                .build();
        approval.approve();
        return approval;
    }

    private static OrderExecution executing() {
        OrderExecution execution = OrderExecution.requested("exec-1", APPROVAL_ID, USER_ID, 7, "demo", "KIS", NOW);
        execution.markExecuting();
        return execution;
    }

    private static Order partiallyFilled() {
        Order order = Order.submitting(null, 2L, USER_ID, 7, "demo", "KIS", "005930", "삼성전자",
                OrderSide.BUY, OrderType.LIMIT, 3L, 70000L, NOW_INSTANT);
        order.markSubmitted("0016300100", NOW_INSTANT);
        order.applyReconciliation(new OrderSnapshotInterpretation(
                OrderStatus.PARTIALLY_FILLED, 1L, 70000L, BigDecimal.valueOf(70000), 2L,
                null, null, null), NOW_INSTANT);
        return order;
    }
}
