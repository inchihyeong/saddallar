package com.ssafy._dollars.domain.account.dto.response;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.within;

import java.util.List;

import org.junit.jupiter.api.Test;

import com.ssafy._dollars.domain.investment_bank.client.KisBalanceSnapshot;
import com.ssafy._dollars.domain.investment_bank.client.KisBalanceSnapshot.Holding;

class AccountBalanceResponseTest {

    // 삼성전자 10주 @ 250,000 = 2,500,000 (매입 2,400,000, +100,000, +4.17%)
    // SK하이닉스 5주 @ 100,000 = 500,000 (매입 550,000, −50,000, −9.09%)
    // D+2 정산 예수금 2,000,000 → 총 자산 5,000,000
    // 💰 예수금(dnca) 은 2,550,000 으로 다르게 둔다 — 오늘 SK하이닉스를 산 상황. dnca 를 읽으면
    //    비중 합이 100 을 넘어 아래 테스트가 잡는다.
    private static final Holding SAMSUNG = new Holding(
            "005930", "삼성전자", 10, 8, 240_000, 250_000, 2_400_000, 2_500_000, 100_000, 4.17);
    private static final Holding HYNIX = new Holding(
            "000660", "SK하이닉스", 5, 5, 110_000, 100_000, 550_000, 500_000, -50_000, -9.09);

    private static final KisBalanceSnapshot SNAPSHOT = new KisBalanceSnapshot(
            2_550_000,           // dnca_tot_amt — 결제 전 예수금. 쓰면 안 된다
            2_000_000,           // nxdy_excc_amt (D+1)
            2_000_000,           // prvs_rcdl_excc_amt (D+2) ← 이게 cash
            5_000_000,           // tot_evlu_amt
            2_950_000,           // 매입 합
            50_000,              // 손익 합
            5_000_000,
            List.of(SAMSUNG, HYNIX));

    @Test
    void weightsAreByEvalAmountOverTotalAssetAndSumWithCashTo100() {
        // 💰 도넛 조각은 평가금액 기준이다 (2026-09-16 결정). 주 수 기준이면 10:5 인데 금액은 5:1 이다.
        AccountBalanceResponse r = AccountBalanceResponse.from(SNAPSHOT);

        assertThat(r.positions()).extracting(AccountBalanceResponse.Position::weight)
                .containsExactly(50.0, 10.0);
        assertThat(r.summary().cashRatio()).isEqualTo(40.0);
        double sum = r.summary().cashRatio()
                + r.positions().stream().mapToDouble(AccountBalanceResponse.Position::weight).sum();
        assertThat(sum).as("현금 조각까지 그리면 100 이어야 한다").isCloseTo(100.0, within(0.01));
    }

    @Test
    void totalProfitLossRateIsAgainstPurchaseNotKisAssetChangeRate() {
        // 💰 asst_icdc_erng_rt 는 전일 대비라 손익 −4 에 0.00 이 왔다. 매입 대비로 직접 계산한다.
        AccountBalanceResponse r = AccountBalanceResponse.from(SNAPSHOT);

        assertThat(r.summary().totalProfitLoss()).isEqualTo(50_000);
        assertThat(r.summary().totalProfitLossRate()).isEqualTo(1.69); // 50,000 / 2,950,000
    }

    @Test
    void summaryCarriesDonutCenterAndCardHeader() {
        AccountBalanceResponse.Summary s = AccountBalanceResponse.from(SNAPSHOT).summary();

        assertThat(s.totalAsset()).isEqualTo(5_000_000);
        assertThat(s.stockEvalAmount()).isEqualTo(3_000_000);
        assertThat(s.totalQty()).as("도넛 중앙 Total N주").isEqualTo(15);
        assertThat(s.positionCount()).isEqualTo(2);
    }

    @Test
    void depositIsRawDnca_shownButNeverUsedInRatios() {
        // 한투 앱 "예수금"과 같은 숫자를 보여주되, 비중 계산엔 D+2(cash)만 쓴다.
        AccountBalanceResponse.Summary s = AccountBalanceResponse.from(SNAPSHOT).summary();

        assertThat(s.deposit()).isEqualTo(2_550_000);
        assertThat(s.cash()).isEqualTo(2_000_000);
        assertThat(s.cashRatio()).as("deposit 로 계산했으면 51.0 이 나온다").isEqualTo(40.0);
    }

    @Test
    void positionsKeepPerHoldingRateFromKisUnchanged() {
        // 종목별 수익률은 KIS 가 준 값 그대로다. 우리가 다시 계산해 KIS 앱과 어긋나면 안 된다.
        AccountBalanceResponse r = AccountBalanceResponse.from(SNAPSHOT);

        assertThat(r.positions().get(0).profitLossRate()).isEqualTo(4.17);
        assertThat(r.positions().get(1).profitLossRate()).isEqualTo(-9.09);
    }

    @Test
    void emptyAccountHasNoNaNAndNullRanking() {
        // 계좌만 연결하고 아무것도 안 산 사용자. 분모 0 이 NaN 으로 나가면 JSON 이 깨진다.
        KisBalanceSnapshot empty = new KisBalanceSnapshot(0, 0, 0, 0, 0, 0, 0, List.of());

        AccountBalanceResponse r = AccountBalanceResponse.from(empty);

        assertThat(r.summary().cashRatio()).isZero();
        assertThat(r.summary().totalProfitLossRate()).isZero();
        assertThat(r.summary().totalQty()).isZero();
        assertThat(r.positions()).isEmpty();
    }

    @Test
    void cashIsSettledD2NotRawDeposit() {
        // 💰 실측(2026-09-16): dnca 29,390 / D+2 28,208 / 총 29,946. 총 자산과 맞는 건 D+2 다.
        AccountBalanceResponse.Summary s = AccountBalanceResponse.from(SNAPSHOT).summary();

        assertThat(s.cash()).isEqualTo(2_000_000).isNotEqualTo(s.deposit());
    }

    @Test
    void cashOnlyAccountIsAllCash() {
        KisBalanceSnapshot cashOnly = new KisBalanceSnapshot(
                1_000_000, 1_000_000, 1_000_000, 1_000_000, 0, 0, 1_000_000, List.of());

        AccountBalanceResponse.Summary s = AccountBalanceResponse.from(cashOnly).summary();

        assertThat(s.cashRatio()).isEqualTo(100.0);
        assertThat(s.stockEvalAmount()).isZero();
    }

    @Test
    void fallsBackToCashPlusHoldingsWhenKisTotalIsBlank() {
        KisBalanceSnapshot noTotal = new KisBalanceSnapshot(
                2_550_000, 2_000_000, 2_000_000, 0 /* tot_evlu_amt 없음 */, 2_950_000, 50_000, 0,
                List.of(SAMSUNG, HYNIX));

        assertThat(AccountBalanceResponse.from(noTotal).summary().totalAsset()).isEqualTo(5_000_000);
    }

    @Test
    void percentRoundsHalfUpToTwoDecimals() {
        assertThat(AccountBalanceResponse.percent(1, 3)).isEqualTo(33.33);
        assertThat(AccountBalanceResponse.percent(2, 3)).isEqualTo(66.67);
        assertThat(AccountBalanceResponse.percent(-40, 609)).isEqualTo(-6.57);
        assertThat(AccountBalanceResponse.percent(5, 0)).isZero();
    }
}
