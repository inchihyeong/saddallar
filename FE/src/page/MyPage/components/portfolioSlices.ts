import type { BalancePosition, BalanceSummary } from "../../../api/accountApi";

/**
 * 도넛에 그릴 조각.
 *
 * <p>비중 분모가 총자산(현금 포함)이라 `cashRatio + Σweight = 100` 이 된다.
 * 그래서 현금도 종목과 같은 자격으로 한 조각을 차지한다.</p>
 */
export interface PortfolioSlice {
  key: string;
  label: string;
  /** 총자산 대비 % */
  weight: number;
  color: string;
  /** 현금·기타처럼 개별 종목이 아닌 조각 */
  aggregate: boolean;
}

/**
 * 도넛 색.
 *
 * <p>dataviz 검증기(`validate_palette.js`)를 카드 배경 `#111116` 기준
 * `--mode dark --pairs all` 로 돌려 통과한 조합만 쓴다. 종목 색은 앞 세 슬롯이
 * 전부 통과했고(최악 CVD ΔE 9.4, 일반 시야 ΔE 20.9), 네 번째부터는 같은 조건에서
 * 실패한다(노랑↔주황 CVD ΔE 4.8). 그래서 종목은 세 개까지만 색으로 구분하고
 * 나머지는 "기타"로 접는다.</p>
 *
 * <p>현금과 기타는 채도를 뺀 중립색이다. "보유 종목이 아니다"를 색상 유무로
 * 먼저 구분시키고, 둘 사이는 명도로 갈라 색각 이상에서도 남는다.</p>
 */
const POSITION_COLORS = ["#3987e5", "#d95926", "#199e70"];
const CASH_COLOR = "#c3c2b7";
const OTHER_COLOR = "#585866";

/** 도넛은 한눈에 읽는 비율 그림이다. 조각이 늘수록 그 역할을 잃는다. */
const MAX_POSITION_SLICES = POSITION_COLORS.length;

/**
 * 잔고 응답을 도넛 조각으로 바꾼다.
 *
 * <p>비중이 큰 것부터 세 종목만 개별 조각으로 두고, 남는 종목은 하나로 접는다.
 * 접힌 몫은 남은 종목들의 weight 합이라 전체 합은 그대로 100 이 된다.</p>
 */
export const toPortfolioSlices = (
  summary: BalanceSummary,
  positions: BalancePosition[],
): PortfolioSlice[] => {
  const ranked = [...positions].sort((left, right) => right.weight - left.weight);
  const shown = ranked.slice(0, MAX_POSITION_SLICES);
  const folded = ranked.slice(MAX_POSITION_SLICES);

  const slices: PortfolioSlice[] = shown.map((position, index) => ({
    key: position.symbol,
    label: position.name,
    weight: position.weight,
    color: POSITION_COLORS[index],
    aggregate: false,
  }));

  if (folded.length > 0) {
    slices.push({
      key: "__others__",
      label: `기타 ${folded.length}종목`,
      weight: Number(folded.reduce((sum, position) => sum + position.weight, 0).toFixed(2)),
      color: OTHER_COLOR,
      aggregate: true,
    });
  }

  if (summary.cashRatio > 0) {
    slices.push({
      key: "__cash__",
      label: "현금",
      weight: summary.cashRatio,
      color: CASH_COLOR,
      aggregate: true,
    });
  }

  return slices;
};

export const formatWon = (value: number) => `${value.toLocaleString("ko-KR")}원`;

export const formatRate = (rate: number) => `${rate > 0 ? "+" : ""}${rate.toFixed(2)}%`;
