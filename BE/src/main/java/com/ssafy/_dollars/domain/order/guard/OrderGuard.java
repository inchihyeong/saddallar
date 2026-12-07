package com.ssafy._dollars.domain.order.guard;

import org.springframework.stereotype.Component;

import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

/**
 * 주문이 증권사로 나가기 전에 통과해야 하는 관문.
 *
 * <p>승인안을 APPROVED 로 바꾸기 전에 본다. 여기서 막힌 주문은 실행 기록도 주문 행도
 * 남기지 않고, 승인안은 READY 로 남는다. 스위치를 다시 켜면 같은 카드에서 이어서 누를 수 있다.</p>
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class OrderGuard {

    private final OrderGuardProperties properties;

    public void check(OrderApproval approval) {
        if (!properties.enabled()) {
            reject(approval, "ORDER_BLOCKED", amountOf(approval));
            throw new BusinessException(ErrorCode.ORDER_BLOCKED);
        }
        if (!properties.hasAmountLimit()) {
            return;
        }

        Long amount = amountOf(approval);
        if (amount == null) {
            // 금액을 알 수 없는 주문은 한도를 지켰는지 확인할 방법이 없다. 통과시키지 않는다.
            reject(approval, "ORDER_AMOUNT_UNKNOWN", null);
            throw new BusinessException(ErrorCode.ORDER_AMOUNT_UNKNOWN);
        }
        if (amount > properties.maxAmount()) {
            reject(approval, "ORDER_AMOUNT_LIMIT_EXCEEDED", amount);
            throw new BusinessException(ErrorCode.ORDER_AMOUNT_LIMIT_EXCEEDED);
        }
    }

    /**
     * 한도와 견줄 금액.
     *
     * <p>시장가 주문은 체결가를 모르므로, 미리 계산해 둔 최악의 경우 금액을 먼저 쓴다.
     * 그 값이 없을 때만 예상 금액으로 잰다.</p>
     */
    private static Long amountOf(OrderApproval approval) {
        return approval.getWorstCaseAmount() != null
                ? approval.getWorstCaseAmount()
                : approval.getEstimatedAmount();
    }

    private void reject(OrderApproval approval, String reason, Long amount) {
        log.atWarn()
                .addKeyValue("event", "order_blocked")
                .addKeyValue("reason", reason)
                .addKeyValue("approvalId", approval.getApprovalId())
                .addKeyValue("userId", approval.getUserId())
                .addKeyValue("environment", approval.getEnvironment())
                .addKeyValue("symbol", approval.getSymbol())
                .addKeyValue("quantity", approval.getQuantity())
                .addKeyValue("amount", amount)
                .addKeyValue("maxAmount", properties.maxAmount())
                .log("Order rejected before dispatch");
    }
}
