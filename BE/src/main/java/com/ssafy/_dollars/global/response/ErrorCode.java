package com.ssafy._dollars.global.response;

import lombok.Getter;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;

@Getter
@RequiredArgsConstructor
public enum ErrorCode {

    INVALID_AUTH_CODE(HttpStatus.UNAUTHORIZED, "유효하지 않은 인가 코드입니다."),
    INVALID_TOKEN(HttpStatus.UNAUTHORIZED, "유효하지 않은 토큰입니다."),
    UNAUTHORIZED(HttpStatus.UNAUTHORIZED, "인증이 필요합니다."),
    FORBIDDEN(HttpStatus.FORBIDDEN, "접근 권한이 없습니다."),

    INVALID_INPUT(HttpStatus.BAD_REQUEST, "잘못된 요청입니다."),
    RESOURCE_NOT_FOUND(HttpStatus.NOT_FOUND, "요청한 리소스를 찾을 수 없습니다."),
    USER_NOT_FOUND(HttpStatus.NOT_FOUND, "사용자를 찾을 수 없습니다."),
    ACCOUNT_ALREADY_CONNECTED(HttpStatus.CONFLICT, "이미 연결된 계좌가 있습니다."),
    ACCOUNT_CONNECTION_IN_PROGRESS(HttpStatus.CONFLICT, "계좌 연동이 진행 중입니다."),
    ACCOUNT_OPERATION_IN_PROGRESS(HttpStatus.CONFLICT, "계좌 관련 작업이 진행 중입니다."),
    CHAT_AI_JOB_IN_PROGRESS(HttpStatus.CONFLICT, "현재 대화에서 AI 응답 작업이 진행 중입니다."),
    ORDER_APPROVAL_CONFLICT(HttpStatus.CONFLICT, "주문 승인안 식별자가 이미 다른 내용으로 사용되었습니다."),
    ORDER_APPROVAL_EXPIRED(HttpStatus.CONFLICT, "주문 승인안의 유효 시간이 만료되었습니다."),
    ORDER_APPROVAL_NOT_APPROVABLE(HttpStatus.CONFLICT, "현재 상태에서는 주문 승인안을 승인할 수 없습니다."),
    ORDER_APPROVAL_NOT_DECLINABLE(HttpStatus.CONFLICT, "현재 상태에서는 주문 승인안을 거절할 수 없습니다."),
    ORDER_EXECUTION_CONFLICT(HttpStatus.CONFLICT, "주문 실행 예약을 생성할 수 없습니다."),
    ORDER_BLOCKED(HttpStatus.SERVICE_UNAVAILABLE, "지금은 주문을 받지 않고 있습니다."),
    ORDER_AMOUNT_LIMIT_EXCEEDED(HttpStatus.FORBIDDEN, "1회 주문 한도를 넘어 주문할 수 없습니다."),
    ORDER_AMOUNT_UNKNOWN(HttpStatus.FORBIDDEN, "주문 금액을 확인할 수 없어 주문하지 못했습니다."),
    AI_CONTEXT_TOO_LARGE(HttpStatus.BAD_REQUEST, "AI 요청 컨텍스트가 너무 큽니다."),
    SERVICE_UNAVAILABLE(HttpStatus.SERVICE_UNAVAILABLE, "서비스를 일시적으로 사용할 수 없습니다. 잠시 후 다시 시도해주세요."),
    TOKEN_REFRESH_UNAVAILABLE(HttpStatus.SERVICE_UNAVAILABLE, "토큰을 조회할 수 없습니다. 잠시 후 다시 시도해주세요."),
    INTERNAL_ERROR(HttpStatus.INTERNAL_SERVER_ERROR, "서버 오류가 발생했습니다."),

    INVALID_IB_CREDENTIALS(HttpStatus.BAD_REQUEST, "증권사 API 키가 올바르지 않습니다."),
    INVALID_IB_ACCOUNT(HttpStatus.BAD_REQUEST, "증권사 계좌정보가 올바르지 않습니다."),
    IB_RATE_LIMITED(HttpStatus.TOO_MANY_REQUESTS, "증권사 요청 제한에 걸렸습니다. 잠시 후 다시 시도해주세요."),
    IB_UNAVAILABLE(HttpStatus.BAD_GATEWAY, "증권사 서버와 통신할 수 없습니다. 잠시 후 다시 시도해주세요."),
    UNSUPPORTED_IB(HttpStatus.BAD_REQUEST, "지원하지 않는 증권사입니다.");

    private final HttpStatus status;
    private final String message;
}
