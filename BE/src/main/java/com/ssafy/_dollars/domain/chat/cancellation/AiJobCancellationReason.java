package com.ssafy._dollars.domain.chat.cancellation;

import com.ssafy._dollars.domain.chat.constant.AiJobTerminalCodes;

public enum AiJobCancellationReason {

    USER_CANCELLED(
            AiJobTerminalCodes.USER_CANCELLED,
            "응답 생성을 취소했습니다."
    ),
    CHAT_DELETED(
            AiJobTerminalCodes.CHAT_DELETED,
            "채팅이 삭제되어 응답 생성을 종료했습니다."
    );

    private final String terminalCode;
    private final String publicMessage;

    AiJobCancellationReason(String terminalCode, String publicMessage) {
        this.terminalCode = terminalCode;
        this.publicMessage = publicMessage;
    }

    public String terminalCode() {
        return terminalCode;
    }

    public String publicMessage() {
        return publicMessage;
    }
}
