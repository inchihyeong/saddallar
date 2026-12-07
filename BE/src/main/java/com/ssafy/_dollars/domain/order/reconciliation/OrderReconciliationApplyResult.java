package com.ssafy._dollars.domain.order.reconciliation;

import com.ssafy._dollars.domain.order.entity.OrderStatus;

public sealed interface OrderReconciliationApplyResult permits
        OrderReconciliationApplyResult.Applied,
        OrderReconciliationApplyResult.SuspendedDiscrepancy,
        OrderReconciliationApplyResult.SuspendedUnsupported,
        OrderReconciliationApplyResult.StaleClaim {

    record Applied(Long orderId, OrderStatus status, long stateVersion, boolean userVisibleChange)
            implements OrderReconciliationApplyResult { }

    record SuspendedDiscrepancy(Long orderId, String code)
            implements OrderReconciliationApplyResult { }

    record SuspendedUnsupported(Long orderId, String code)
            implements OrderReconciliationApplyResult { }

    record StaleClaim(Long orderId) implements OrderReconciliationApplyResult { }
}
