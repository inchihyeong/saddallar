package com.ssafy._dollars.domain.investment_bank.client;

import java.util.List;

/**
 * KIS inquire-balance 응답을 우리 이름으로 옮긴 것. 금액 단위는 원, 수량은 주.
 *
 * <p>필드 이름은 MCP 의 {@code get_account_balance}·{@code get_holdings} 응답과 같다.
 * 같은 데이터가 챗봇(에이전트 경로)과 마이페이지(REST 경로) 두 곳으로 나가는데,
 * 이름이 다르면 프론트가 두 벌을 관리해야 한다.</p>
 *
 * <p>💰 {@code sellableQty} 는 보유수량({@code hldg_qty})이 아니라 주문가능수량
 * ({@code ord_psbl_qty})이다. 미결제·기주문 수량이 빠진 값이고, 매도 가능 여부는
 * 이걸로 판단한다.</p>
 */
public record KisBalanceSnapshot(
        long cash,
        long settlementD1,
        long settlementD2,
        long totalEvalAmount,
        long totalPurchaseAmount,
        long totalProfitLoss,
        long netAssetAmount,
        List<Holding> holdings
) {

    public record Holding(
            String symbol,
            String name,
            long qty,
            long sellableQty,
            long avgPrice,
            long currentPrice,
            long purchaseAmount,
            long evalAmount,
            long profitLoss,
            double profitLossRate
    ) {
    }
}
