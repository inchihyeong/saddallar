"""계좌 tool.

넷 다 같은 KIS 응답(`TTTC8434R`)에서 나오지만 tool은 나눠 둔다 — 합치면
"잔고 얼마야" 한마디에 보유종목 배열 전체가 딸려 나오고, **그 JSON이 이후 모든
LLM 라운드에 계속 재전송된다.**

docstring 이 곧 LLM 프롬프트다. 소형 모델이 셋 중 뭘 고를지 헷갈리지 않도록
**"뭘 포함하지 않는지"** 를 반드시 적는다.
"""

from typing import Any, Literal

from mcp.server.mcpserver import Context

from app.auth import extract_context
from app.clients import get_kis_client, master
from app.clients.kis import KisClient
from app.envelope import ErrorCode, ToolError, tool_envelope
from app.server import mcp


def _i(raw: dict[str, Any], key: str, default: int = 0) -> int:
    try:
        return int(float(raw.get(key) or default))
    except (TypeError, ValueError):
        return default


def _f(raw: dict[str, Any], key: str, default: float = 0.0) -> float:
    try:
        return float(raw.get(key) or default)
    except (TypeError, ValueError):
        return default


def to_holding(row: dict[str, Any]) -> dict[str, Any]:
    """KIS inquire-balance output1 한 줄 → 우리 응답 형태."""
    return {
        "symbol": row.get("pdno"),
        "name": row.get("prdt_name"),
        "qty": _i(row, "hldg_qty"),
        # 보유수량이 아니라 주문가능수량이다. 미결제·기주문 수량이 빠진다.
        "sellableQty": _i(row, "ord_psbl_qty"),
        "avgPrice": _i(row, "pchs_avg_pric"),
        "currentPrice": _i(row, "prpr"),
        "purchaseAmount": _i(row, "pchs_amt"),
        "evalAmount": _i(row, "evlu_amt"),
        "profitLoss": _i(row, "evlu_pfls_amt"),
        "profitLossRate": _f(row, "evlu_pfls_rt"),
    }


def to_balance(s: dict[str, Any]) -> dict[str, Any]:
    """KIS inquire-balance output2 → 잔고 요약.

    💰 `cash` 는 예수금(`dnca_tot_amt`)이 아니라 **D+2 정산 예수금(`prvs_rcdl_excc_amt`)** 이다.
    주식은 매수 후 2영업일 뒤 결제되는데 예수금은 그때까지 줄지 않는다. 오늘 산 종목이
    있으면 그 대금이 예수금에도 주식 평가에도 들어가 "현금 + 주식 > 총자산" 이 된다.
    2026-09-16 BE 실측 — dnca 29,390 / D+2 25,822 / 주식 4,112 / 총(tot_evlu_amt) 29,934.
    총자산과 맞는 건 D+2 다. 예수금은 한투 앱 표기와 맞추기 위해 `deposit` 으로 따로 준다.
    """
    return {
        "cash": _i(s, "prvs_rcdl_excc_amt"),
        "deposit": _i(s, "dnca_tot_amt"),
        "settlementD1": _i(s, "nxdy_excc_amt"),
        "settlementD2": _i(s, "prvs_rcdl_excc_amt"),
        "totalEvalAmount": _i(s, "tot_evlu_amt"),
        "totalPurchaseAmount": _i(s, "pchs_amt_smtl_amt"),
        "totalProfitLoss": _i(s, "evlu_pfls_smtl_amt"),
        "netAssetAmount": _i(s, "nass_amt"),
    }


def _pct(part: int, whole: int) -> float:
    return round(part / whole * 100, 2) if whole else 0.0


def to_portfolio(rows: list[dict[str, Any]], s: dict[str, Any]) -> dict[str, Any]:
    """KIS inquire-balance 전체 → 포트폴리오 집계. LLM 이 산수하지 않도록 여기서 끝낸다.

    비중 분모는 총자산(현금 포함)이라 `cashRatio + Σweight = 100` 이다. 현금은 `to_balance`
    와 같은 이유로 D+2 다 — dnca 로 하면 합이 100 을 넘는다 (BE 실측 103.9).

    💰 `totalProfitLossRate` 는 KIS `asst_icdc_erng_rt` 를 쓰지 않는다. 그건 자산증감률
    (전일 대비)이라 손익 −4 인데 0.00 이 왔다 (2026-09-11 실측). `손익 ÷ 매입금액` 으로
    계산한다 — 종목별 `profitLossRate`(`evlu_pfls_rt`) 와 같은 정의라 합계와 종목이 맞는다.
    """
    holdings = [to_holding(r) for r in rows]
    cash = _i(s, "prvs_rcdl_excc_amt")
    total = _i(s, "tot_evlu_amt") or (cash + sum(h["evalAmount"] for h in holdings))
    profit_loss = _i(s, "evlu_pfls_smtl_amt")

    positions = [
        {
            "symbol": h["symbol"],
            "name": h["name"] or master.name_of(h["symbol"] or ""),
            "weight": _pct(h["evalAmount"], total),
            "evalAmount": h["evalAmount"],
            "profitLoss": h["profitLoss"],
            "profitLossRate": h["profitLossRate"],
        }
        for h in holdings
    ]
    ranked = sorted(positions, key=lambda p: p["profitLossRate"], reverse=True)

    return {
        "totalEvalAmount": total,
        "cash": cash,
        "cashRatio": _pct(cash, total),
        "totalProfitLoss": profit_loss,
        "totalProfitLossRate": _pct(profit_loss, _i(s, "pchs_amt_smtl_amt")),
        "positions": positions,
        "topGainer": ranked[0] if ranked else None,
        "topLoser": ranked[-1] if ranked else None,
        "positionCount": len(positions),
    }


async def _balance(client: KisClient) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    res = await client.inquire_balance()
    rows = res.get("output1") or []
    summary = (res.get("output2") or [{}])[0]
    return rows, summary


@mcp.tool()
@tool_envelope
async def get_account_balance(ctx: Context) -> dict[str, Any]:
    """현금과 계좌 총액만 조회한다. 보유 종목 목록은 포함하지 않는다.

    "잔고 얼마야", "현금 얼마 있어", "총 얼마야" 류의 질문에 쓴다.
    보유 종목이 궁금하면 get_holdings 를 쓴다.

    cash 는 결제가 끝난 현금(D+2 정산 예수금)이고, deposit 은 증권사 앱에 "예수금"으로
    표시되는 금액이다. 오늘 매수한 대금은 deposit 에서 아직 빠지지 않아 둘이 다를 수 있다.
    총자산(totalEvalAmount) = cash + 주식 평가금액 이다.

    주의: cash 와 실제 주문 가능 금액도 다르다. 매수 가능 금액이 필요하면 get_orderable_qty 를 쓴다.
    """
    rc = extract_context(ctx)
    _, s = await _balance(await get_kis_client(rc))
    return to_balance(s)


@mcp.tool()
@tool_envelope
async def get_holdings(ctx: Context) -> dict[str, Any]:
    """보유 종목 목록을 조회한다. 종목별 수량·평단가·평가손익을 준다.

    "뭐 갖고 있어", "삼성전자 몇 주 있지", "내 종목 보여줘" 류의 질문에 쓴다.

    매도 가능 여부는 qty(보유수량)가 아니라 sellableQty(주문가능수량)로 판단한다.
    당일 매수분처럼 아직 팔 수 없는 수량이 있어 둘은 다를 수 있다.

    보유 종목이 없으면 빈 목록을 반환한다. 오류가 아니다.
    """
    rc = extract_context(ctx)
    rows, _ = await _balance(await get_kis_client(rc))
    return {"holdings": [to_holding(r) for r in rows]}


@mcp.tool()
@tool_envelope
async def get_orderable_qty(
    symbol: str,
    side: Literal["BUY", "SELL"],
    ctx: Context,
    price: int | None = None,
) -> dict[str, Any]:
    """지금 이 종목을 몇 주까지 사거나 팔 수 있는지 조회한다.

    BUY 는 주문가능현금과 매수 가능 수량을, SELL 은 보유수량과 매도가능수량을 준다.
    주문 전에 확인하면 수량 부족으로 거절되는 것을 막을 수 있다.

    BUY 일 때 price(주문 단가)를 주면 그 가격 기준으로 수량을 계산한다.
    생략하면 현재가로 계산한다.
    """
    rc = extract_context(ctx)
    client = await get_kis_client(rc)

    if side == "SELL":
        rows, _ = await _balance(await get_kis_client(rc))
        row = next((r for r in rows if r.get("pdno") == symbol), None)
        if row is None:
            raise ToolError(ErrorCode.INVALID_HOLDING)
        return {
            "side": "SELL",
            "symbol": symbol,
            "holdingQty": _i(row, "hldg_qty"),
            "sellableQty": _i(row, "ord_psbl_qty"),
        }

    if price is None:
        quote = await client.inquire_price(symbol)
        price = _i(quote.get("output") or {}, "stck_prpr")

    out = (await client.inquire_psbl_order(symbol, price)).get("output") or {}
    return {
        "side": "BUY",
        "symbol": symbol,
        "orderableCash": _i(out, "ord_psbl_cash"),
        # 💰 max_buy_qty 가 아니라 nrcvb_buy_qty(미수없는매수수량)를 쓴다.
        # max_buy_qty 는 대용·재사용금액을 포함해 빚내서 사는 수량이 섞인다.
        "orderableQty": _i(out, "nrcvb_buy_qty"),
        "basePrice": _i(out, "psbl_qty_calc_unpr", price),
    }


@mcp.tool()
@tool_envelope
async def analyze_portfolio(ctx: Context) -> dict[str, Any]:
    """포트폴리오를 집계한다. 종목별 비중, 현금 비중, 최고/최저 수익 종목을 준다.

    "포트폴리오 분석해줘", "뭐가 제일 수익 좋아", "비중 어때" 류의 질문에 쓴다.

    비중과 수익률은 서버가 계산해서 준다. 직접 계산하지 말고 받은 값을 그대로 쓴다.
    비중(weight)은 평가금액 기준이고 cashRatio 와 모든 weight 의 합은 100 이다.
    수익률은 매입 대비 수익률이며 오늘 하루의 등락률이 아니다.
    """
    rc = extract_context(ctx)
    rows, s = await _balance(await get_kis_client(rc))
    return to_portfolio(rows, s)
