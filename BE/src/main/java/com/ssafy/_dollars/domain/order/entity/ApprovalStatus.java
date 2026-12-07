package com.ssafy._dollars.domain.order.entity;

public enum ApprovalStatus {
    READY,
    APPROVED,
    EXPIRED,
    SUPERSEDED,
    SUBMITTED,
    PARTIALLY_FILLED,
    FILLED,
    REJECTED,
    CANCELED,
    // 사용자가 주문을 보내기 전에 거절했다. CANCELED 는 이미 나간 주문이 취소된 경우다.
    DECLINED,
    // 화면 표시 전용이다. 주문을 보냈지만 증권사 결과를 확인하지 못했다. DB 에는 저장하지 않는다.
    UNKNOWN
}
