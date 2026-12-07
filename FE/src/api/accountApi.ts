import { authorizedRequest } from "./apiClient";

export type TradingEnvironment = "real" | "demo";

/** GET /v1/accounts — DB 만 읽는다. 연결된 계좌가 없으면 404. */
export interface ConnectedAccount {
  accountId: number;
  ibId: number;
  ibName: string;
  ibCode: string;
  tradingEnvironment: TradingEnvironment;
  /** `****5678-01` 형태. 서버가 이미 마스킹해서 내려준다. */
  maskedAccountNumber: string;
}

export interface BalanceSummary {
  totalAsset: number;
  /** 한국투자 앱 "예수금"과 같은 값. 표시용이며 어떤 계산에도 쓰지 않는다. */
  deposit: number;
  /** D+2 정산 예수금. 총자산·비중 계산의 기준. */
  cash: number;
  stockEvalAmount: number;
  totalProfitLoss: number;
  /** 손익 ÷ 매입금액, 소수 둘째 자리까지. 일간 등락률이 아니다. */
  totalProfitLossRate: number;
  cashRatio: number;
  positionCount: number;
  totalQty: number;
}

export interface BalancePosition {
  symbol: string;
  name: string;
  qty: number;
  /** 총자산(현금 포함) 대비 평가금액 비중 %. cashRatio 와 합하면 100 이 된다. */
  weight: number;
  currentPrice: number;
  avgPrice: number;
  evalAmount: number;
  profitLoss: number;
  profitLossRate: number;
}

/**
 * GET /v1/accounts/balance — KIS 를 실시간으로 부른다. 수백 ms 걸리고,
 * 계좌 미연결 404 · 증권사 요청 제한 429 · 증권사 장애 502 가 따로 온다.
 */
export interface AccountBalance {
  summary: BalanceSummary;
  positions: BalancePosition[];
}

export const getConnectedAccount = (): Promise<ConnectedAccount> =>
  authorizedRequest<ConnectedAccount>("/v1/accounts");

export const getAccountBalance = (): Promise<AccountBalance> =>
  authorizedRequest<AccountBalance>("/v1/accounts/balance");
