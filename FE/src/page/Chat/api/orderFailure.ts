/** 서버 failureCode → 사용자 문구. 목록에 없는 코드는 증권사 메시지 코드 원문이다. */
const FAILURE_MESSAGE: Record<string, string> = {
  TOKEN_ACQUISITION_FAILED: "증권사 인증에 실패했어요. 계좌 연결을 확인해 주세요.",
  ACCOUNT_NOT_AVAILABLE: "계좌 정보가 변경돼 주문을 보내지 못했어요.",
  ORDER_COORDINATION_UNAVAILABLE: "다른 주문이 처리 중이에요. 잠시 후 다시 시도해 주세요.",
  INVALID_ENVIRONMENT: "거래 환경 설정이 올바르지 않아요.",
  KIS_ORDER_REJECTED: "증권사가 주문을 거부했어요.",
  KIS_ORDER_AMBIGUOUS: "주문 결과를 확인하지 못했어요. 주문 내역에서 확인해 주세요.",
  KIS_ORDER_EMPTY_RESPONSE: "주문 결과를 확인하지 못했어요. 주문 내역에서 확인해 주세요.",
  KIS_ORDER_MISSING_ORDER_ID: "주문 결과를 확인하지 못했어요. 주문 내역에서 확인해 주세요.",
};

export const failureMessageFor = (code: string | null): string | null => {
  if (!code) return null;
  // 모르는 코드는 증권사가 준 원문이라 그대로 보여 주면 문의할 때 쓸 수 있다.
  return FAILURE_MESSAGE[code] ?? `증권사가 주문을 거부했어요. (${code})`;
};
