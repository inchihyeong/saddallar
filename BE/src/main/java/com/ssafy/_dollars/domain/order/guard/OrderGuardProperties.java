package com.ssafy._dollars.domain.order.guard;

import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * 주문을 내보내기 전 마지막 방어선 설정.
 *
 * @param enabled   false 면 모든 주문을 막는다. 배포 없이 주문만 끄는 수단이다.
 * @param maxAmount 주문 한 건이 넘을 수 없는 금액(원). 0 이하면 한도를 두지 않는다.
 */
@ConfigurationProperties(prefix = "order.guard")
public record OrderGuardProperties(
        boolean enabled,
        long maxAmount
) {

    public boolean hasAmountLimit() {
        return maxAmount > 0;
    }
}
