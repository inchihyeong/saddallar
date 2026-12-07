package com.ssafy._dollars.domain.order.dto.response;

import static org.assertj.core.api.Assertions.assertThat;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import com.ssafy._dollars.domain.order.entity.ApprovalStatus;
import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.entity.TradeEnvironment;
import com.ssafy._dollars.domain.order.reconciliation.OrderSnapshotInterpretation;

class OrderApprovalResponseTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 9, 21, 1, 0);
    private static final Instant NOW_INSTANT = NOW.toInstant(ZoneOffset.UTC);

    @Test
    @DisplayName("주문을 보내기 전 상태는 실행 기록과 상관없이 그대로 보인다")
    void preOrderStatusesStayAsIs() {
        OrderApproval declined = approval();
        declined.decline();

        assertThat(OrderApprovalResponse.of(approval(), NOW, null).status()).isEqualTo(ApprovalStatus.READY);
        assertThat(OrderApprovalResponse.of(declined, NOW, null).status()).isEqualTo(ApprovalStatus.DECLINED);
        assertThat(OrderApprovalResponse.of(approved(), NOW, null).status()).isEqualTo(ApprovalStatus.APPROVED);
    }

    @Test
    @DisplayName("대사한 주문이 아직 없으면 실행 기록만으로 카드 상태를 정한다")
    void executionDecidesCardStatusBeforeReconciliation() {
        assertThat(status(executing(), null)).isEqualTo(ApprovalStatus.SUBMITTED);

        OrderExecution failed = executing();
        failed.markPreconditionFailed("KIS_ORDER_BLOCKED", "KIS_ORDER_BLOCKED", NOW_INSTANT);
        assertThat(status(failed, null)).isEqualTo(ApprovalStatus.REJECTED);
    }

    @Test
    @DisplayName("대사 결과가 있으면 그 상태를 카드에 그대로 보여 준다")
    void reconciledOrderDecidesCardStatus() {
        assertThat(status(executing(), submitting())).isEqualTo(ApprovalStatus.SUBMITTED);
        assertThat(status(executing(), submitted())).isEqualTo(ApprovalStatus.SUBMITTED);
        assertThat(status(executing(), reconciled(OrderStatus.PARTIALLY_FILLED, 1, 70000L)))
                .isEqualTo(ApprovalStatus.PARTIALLY_FILLED);
        assertThat(status(executing(), reconciled(OrderStatus.FILLED, 3, 210000L)))
                .isEqualTo(ApprovalStatus.FILLED);
        assertThat(status(executing(), reconciled(OrderStatus.CANCELED, 1, 70000L)))
                .isEqualTo(ApprovalStatus.CANCELED);
        assertThat(status(executing(), reconciled(OrderStatus.REJECTED, 0, 0L)))
                .isEqualTo(ApprovalStatus.REJECTED);

        Order failed = submitting();
        failed.markFailed(NOW_INSTANT);
        assertThat(status(executing(), failed)).isEqualTo(ApprovalStatus.REJECTED);

        Order unknown = submitting();
        unknown.markUnknown(NOW_INSTANT);
        assertThat(status(executing(), unknown)).isEqualTo(ApprovalStatus.UNKNOWN);
    }

    @Test
    @DisplayName("주문번호·체결 수량·평균가는 대사 결과에서, 실패 코드는 실행 기록에서 가져온다")
    void carriesFillDetails() {
        OrderApprovalResponse response = OrderApprovalResponse.of(
                approved(), NOW, executing(), reconciled(OrderStatus.PARTIALLY_FILLED, 1, 70000L));

        assertThat(response.orderId()).isEqualTo("0016300100");
        assertThat(response.filledQty()).isEqualTo(1);
        assertThat(response.filledPrice()).isEqualTo(70000L);

        OrderExecution failed = executing();
        failed.markPreconditionFailed("APBK0919", "APBK0919", NOW_INSTANT);
        assertThat(OrderApprovalResponse.of(approved(), NOW, failed, null).failureCode()).isEqualTo("APBK0919");
    }

    @Test
    @DisplayName("평균 체결가는 원 단위로 반올림해서 준다")
    void roundsAveragePrice() {
        Order order = submitted();
        order.applyReconciliation(new OrderSnapshotInterpretation(
                OrderStatus.PARTIALLY_FILLED, 2L, 140001L, new BigDecimal("70000.5000"),
                1L, null, null, null), NOW_INSTANT);

        assertThat(OrderApprovalResponse.of(approved(), NOW, executing(), order).filledPrice()).isEqualTo(70001L);
    }

    private static ApprovalStatus status(OrderExecution execution, Order order) {
        return OrderApprovalResponse.of(approved(), NOW, execution, order).status();
    }

    private static OrderApproval approved() {
        OrderApproval approval = approval();
        approval.approve();
        return approval;
    }

    private static OrderExecution executing() {
        OrderExecution execution = OrderExecution.requested("exec-1", "ord_x", 1L, 7, "demo", "KIS", NOW);
        execution.markExecuting();
        return execution;
    }

    private static Order submitting() {
        return Order.submitting(1L, 2L, 1L, 7, "demo", "KIS", "005930", "삼성전자",
                OrderSide.BUY, OrderType.LIMIT, 3L, 70000L, NOW_INSTANT);
    }

    private static Order submitted() {
        Order order = submitting();
        order.markSubmitted("0016300100", NOW_INSTANT);
        return order;
    }

    private static Order reconciled(OrderStatus status, long filledQty, long filledNotional) {
        Order order = submitted();
        order.applyReconciliation(new OrderSnapshotInterpretation(
                status,
                filledQty,
                filledNotional,
                filledQty > 0 ? BigDecimal.valueOf(filledNotional).divide(BigDecimal.valueOf(filledQty)) : null,
                3L - filledQty,
                null,
                null,
                null), NOW_INSTANT);
        return order;
    }

    private static OrderApproval approval() {
        return OrderApproval.builder()
                .approvalId("ord_x")
                .userId(1L)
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
    }
}
