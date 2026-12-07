package com.ssafy._dollars.domain.investment_bank.client;

/**
 * KIS 가 access token 을 거부했다 — 만료됐거나 폐기됐다.
 *
 * <p>호출자가 캐시를 지우고 재발급 후 <b>한 번</b> 재시도하라는 신호다. 사용자에게
 * 보여줄 오류가 아니라 서비스 계층 내부 제어 흐름이므로 {@code BusinessException}
 * 이 아니다. 두 번째에도 거부되면 그때 사용자 오류로 바꾼다.</p>
 */
public final class KisTokenRejectedException extends RuntimeException {

    public KisTokenRejectedException() {
        // 🔒 메시지에 토큰·계좌번호를 넣지 않는다. 원인은 상태 코드 하나로 충분하다.
        super("KIS rejected the access token");
    }
}
