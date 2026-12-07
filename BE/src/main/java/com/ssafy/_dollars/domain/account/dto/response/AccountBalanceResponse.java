package com.ssafy._dollars.domain.account.dto.response;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.List;

import com.ssafy._dollars.domain.investment_bank.client.KisBalanceSnapshot;

/**
 * 마이페이지 "보유 종목" 대시보드. <b>프론트가 산수를 하지 않게</b> 여기서 끝낸다.
 *
 * <pre>
 * summary.totalAsset      카드 상단 총 자산
 * summary.totalQty        도넛 중앙 "Total N주"
 * positions[].weight      도넛 조각 — 평가금액 기준 % (2026-09-16 결정. 주 수 기준은 금액을 왜곡한다)
 * positions[].profitLossRate  목록 오른쪽 색 숫자 — 매입 대비 수익률 (일간 등락률이 아니다)
 * </pre>
 *
 * <p>필드명은 MCP {@code analyze_portfolio} 와 같다. 챗봇이 "포트폴리오 분석해줘"에
 * 내려주는 것과 마이페이지가 같은 모양이라 프론트가 한 벌만 다룬다.</p>
 *
 * <p>💰 {@code totalProfitLossRate} 는 KIS 의 {@code asst_icdc_erng_rt} 를 쓰지 않는다.
 * 그 값은 자산증감수익률(전일 대비)이라 손익이 −4원인데 0.00 으로 오는 걸 실측했다
 * (2026-09-11). 여기선 {@code 손익 ÷ 매입금액} 으로 계산한다 — 종목별 수익률과 같은 정의다.</p>
 *
 * <p>비중 분모는 <b>총 자산(현금 포함)</b>이다. 그래야 {@code cashRatio + Σweight = 100} 이
 * 되어 도넛에 현금 조각을 그릴 수 있다.</p>
 *
 * <p>💰 <b>{@code cash} 는 예수금({@code dnca_tot_amt})이 아니라 D+2 정산 예수금
 * ({@code prvs_rcdl_excc_amt})이다.</b> 주식은 매수 후 2영업일 뒤 결제되는데, 예수금은 그때까지
 * 줄지 않는다. 오늘 산 종목이 있으면 그 돈이 예수금에도 주식 평가에도 들어가 비중 합이
 * 100 을 넘는다. 2026-09-16 실측 — dnca 29,390 / D+2 28,208 / 주식 1,738 / 총 29,946.
 * 총 자산과 맞는 건 D+2 다. MCP 의 {@code get_account_balance} 는 아직 dnca 를 쓴다(후속).</p>
 *
 * <p>그래도 {@code deposit}(dnca) 은 <b>표시용으로</b> 같이 내려준다. 사용자가 한투 앱을 열면
 * 예수금이 dnca 로 보이는데 우리만 다른 숫자를 보여주면 "왜 달라?"가 된다. 증권 앱들도
 * 예수금과 D+2 를 둘 다 보여준다. 어떤 계산에도 쓰지 않는다.</p>
 *
 * <p>MCP 와 달리 {@code topGainer}·{@code topLoser} 는 없다. positions 에 전부 있는데 둘을
 * 통째로 복사하면 payload 만 커지고 "4번째 종목인가" 헷갈린다. LLM 은 정렬을 못 시켜서
 * 넣어 준 것이고 프론트는 목록을 그대로 그린다.</p>
 */
public record AccountBalanceResponse(
        Summary summary,
        List<Position> positions
) {

    public record Summary(
            long totalAsset,
            long deposit,
            long cash,
            long stockEvalAmount,
            long totalProfitLoss,
            double totalProfitLossRate,
            double cashRatio,
            int positionCount,
            long totalQty
    ) {
    }

    public record Position(
            String symbol,
            String name,
            long qty,
            double weight,
            long currentPrice,
            long avgPrice,
            long evalAmount,
            long profitLoss,
            double profitLossRate
    ) {
    }

    public static AccountBalanceResponse from(KisBalanceSnapshot s) {
        long stockEval = s.holdings().stream().mapToLong(KisBalanceSnapshot.Holding::evalAmount).sum();
        // KIS 총평가(tot_evlu_amt)가 비어 오면 직접 더한다. 실측으로는 cash + Σ평가 와 일치했다.
        long totalAsset = s.totalEvalAmount() > 0 ? s.totalEvalAmount() : s.settlementD2() + stockEval;
        long totalQty = s.holdings().stream().mapToLong(KisBalanceSnapshot.Holding::qty).sum();

        List<Position> positions = s.holdings().stream()
                .map(h -> new Position(
                        h.symbol(), h.name(), h.qty(),
                        percent(h.evalAmount(), totalAsset),
                        h.currentPrice(), h.avgPrice(), h.evalAmount(),
                        h.profitLoss(), h.profitLossRate()))
                .toList();

        long cash = s.settlementD2();   // D+2 정산 예수금. 비중·총자산 계산은 이걸로 — 클래스 주석 참조
        Summary summary = new Summary(
                totalAsset,
                s.cash(),                // dnca_tot_amt. 한투 앱 "예수금"과 같은 숫자. 표시용, 계산엔 안 씀
                cash,
                stockEval,
                s.totalProfitLoss(),
                percent(s.totalProfitLoss(), s.totalPurchaseAmount()),
                percent(cash, totalAsset),
                positions.size(),
                totalQty
        );

        return new AccountBalanceResponse(summary, positions);
    }

    /** {@code part / whole × 100}, 소수 둘째 자리. 분모 0 이면 0 — 빈 계좌에서 NaN 이 나가면 안 된다. */
    static double percent(long part, long whole) {
        if (whole == 0) {
            return 0.0;
        }
        return BigDecimal.valueOf(part)
                .multiply(BigDecimal.valueOf(100))
                .divide(BigDecimal.valueOf(whole), 2, RoundingMode.HALF_UP)
                .doubleValue();
    }
}
