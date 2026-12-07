"""주문 tool.

**이 서버는 주문을 실행하지 않는다.** 검증된 승인안(`approvalId`)만 만들고,
실제 주문은 사용자 승인 후 Java 가 KIS 로 직접 호출한다.

주문 취소·정정은 지원하지 않는다 — 사용자가 증권사 앱에서 직접 취소한다.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from mcp.server.mcpserver import Context

from app.auth import extract_context
from app.calculators import fallback_tick_size, is_valid_tick, worst_fill_price
from app.calculators.pricing import round_to_tick
from app.clients import get_kis_client
from app.clients.kis import ORD_DVSN_LIMIT, ORD_DVSN_MARKET
from app.config import settings
from app.envelope import ErrorCode, ToolError, tool_envelope
from app.guards.market import KST, check_market_open
from app.guards.trading import check_killswitch, check_limits, check_whitelist
from app.server import mcp
from app.tools.account import to_holding
from app.tools.quote import to_quote

DRAFT_TTL = timedelta(minutes=3)

# ⚠️ `qty="ALL"` 같은 문자열을 여기서 받아주려던 계획은 불가능하다.
# MCP 프레임워크가 tool 호출 전에 스키마(`qty: int | None`)로 검증해 거절한다
# ("Tool ... rejected arguments: ['qty']"). tool 함수 본문에 도달하지 못한다.
# 관대하게 받으려면 `qty: int | str` union 이 필요한데, 그건 소형 모델 때문에
# 없앤 바로 그 union 이다. 그래서 전량 매도는 `full_sell` 한 길만 남긴다.


@mcp.tool()
@tool_envelope
async def create_order_draft(
    symbol: str,
    side: Literal["BUY", "SELL"],
    ctx: Context,
    qty: int | None = None,
    full_sell: bool = False,
    order_type: Literal["LIMIT", "MARKET"] = "LIMIT",
    price: int | None = None,
    origin_utterance: str = "",
) -> dict[str, Any]:
    """주문 승인안을 만든다. 주문을 실제로 내지는 않는다.

    호가단위·상하한가·잔고·매도가능수량을 검증한 뒤 approvalId 를 발급한다.
    사용자가 승인 카드를 눌러야 실제 주문이 나간다. 승인안은 3분 뒤 만료된다.

    LIMIT(지정가)은 price 가 필요하다. MARKET(시장가)은 price 를 무시하며
    체결 가격이 확정되지 않으므로 estimatedAmount 는 추정치다(isEstimate=true).
    기본은 지정가로 제안하고, 사용자가 즉시 체결을 원할 때만 시장가를 쓴다.

    전량 매도는 qty 를 비우고 full_sell=true 로 지정한다. 수량은 서버가
    매도가능수량으로 확정한다. 직접 계산하지 않는다.

    응답의 숫자를 다시 계산하거나 반올림하지 않는다. 받은 값을 그대로 전달한다.
    """
    rc = extract_context(ctx)

    # --- 가드가 가장 먼저다 (명세 검증순서 ①②) ---
    # 킬스위치가 켜져 있으면 KIS를 부르기도 전에 막는다.
    await check_killswitch()
    check_whitelist(symbol)
    # 💰 클라이언트 생성이 가드보다 **뒤다.** 실연동에서 이게 DB·Redis 를 왕복하므로,
    # 킬스위치가 켜진 요청은 아무 외부 자원도 건드리지 않고 끝나야 한다.
    client = await get_kis_client(rc)
    # 장이 닫혀 있으면 어차피 KIS 가 거절한다. 먼저 걸러야 LLM 이
    # "일시적 오류"로 얼버무리지 않고 휴장이라고 정확히 말한다.
    await check_market_open(client)

    if full_sell:
        qty = None
    if full_sell and side == "BUY":
        raise ToolError(ErrorCode.INVALID_QTY, "전량 매수는 지원하지 않습니다.")
    if not full_sell and (qty is None or qty <= 0):
        raise ToolError(ErrorCode.INVALID_QTY)

    quote = to_quote((await client.inquire_price(symbol)).get("output") or {}, symbol)

    # --- 종목 상태 ---
    if quote["isHalted"]:
        raise ToolError(ErrorCode.TRADING_HALTED)

    # --- 주문유형 ---
    if order_type == "MARKET" and not settings.allow_market_order:
        raise ToolError(
            ErrorCode.ORDER_TYPE_NOT_ALLOWED,
            "현재는 지정가 주문만 가능합니다.",
        )

    # --- 가격 (LIMIT 만) ---
    tick = quote["tickSize"] or fallback_tick_size(quote["price"])
    warnings: list[str] = []

    # 💰 관리종목은 막지 않고 **경고한다.** 거래는 되지만 상장폐지 위험이 있는
    # 종목이라 사용자가 알고 결정해야 한다. 막아 버리면 실제 보유 종목을 팔 수도
    # 없게 된다 — 이 계좌가 관리종목(CMG제약)을 실제로 들고 있어서 드러났다.
    if quote["isAdminIssue"]:
        warnings.append("관리종목입니다. 상장폐지 위험이 있어 주의가 필요합니다.")

    if order_type == "LIMIT":
        if price is None or price <= 0:
            raise ToolError(ErrorCode.INVALID_PRICE, "지정가 주문은 가격이 필요합니다.")
        if not is_valid_tick(price, tick):
            raise ToolError(
                ErrorCode.INVALID_PRICE,
                f"이 종목의 호가단위는 {tick:,}원입니다. "
                f"{price:,}원 대신 {round_to_tick(price, tick):,}원으로 주문해 주세요.",
            )
        if not (quote["lowerLimit"] <= price <= quote["upperLimit"]):
            raise ToolError(
                ErrorCode.INVALID_PRICE,
                f"주문 가격이 가격제한폭을 벗어났습니다. "
                f"({quote['lowerLimit']:,}원 ~ {quote['upperLimit']:,}원)",
            )
    else:
        if price is not None:
            warnings.append("시장가 주문이라 지정한 가격은 무시됩니다.")
        price = None
        warnings.append("시장가 주문입니다. 실제 체결 가격은 예상과 다를 수 있습니다.")

    # --- 수량 확정 (전량 매도) ---
    holding: dict[str, Any] | None = None
    if side == "SELL":
        rows = (await client.inquire_balance()).get("output1") or []
        row = next((r for r in rows if r.get("pdno") == symbol), None)
        if row is None:
            raise ToolError(ErrorCode.INVALID_HOLDING)
        holding = to_holding(row)

        if full_sell:
            qty = holding["sellableQty"]
            if qty <= 0:
                raise ToolError(
                    ErrorCode.INVALID_HOLDING,
                    "지금 매도할 수 있는 수량이 없습니다.",
                )
            warnings.append(f"보유 종목 전량({qty}주)을 매도합니다.")

    assert qty is not None

    # --- 금액 ---
    # 시장가는 체결가가 확정되지 않아 두 숫자를 같이 만든다 — 현재가 기준 추정치
    # (estimated)와 최악의 체결가 기준(worst_case). 어느 쪽이 최악인지는 side 로
    # 갈린다 (→ worst_fill_price).
    #
    # 💰 worst_case 는 **개발 상한과 화면 표시용**이다. "살 수 있냐"는 우리가
    # 계산하지 않고 KIS 에 묻는다 (아래 잔고 블록).
    is_estimate = order_type == "MARKET"
    reference_price = quote["price"] if is_estimate else price
    assert reference_price is not None
    estimated = reference_price * qty
    worst_unit = (
        worst_fill_price(side, quote["upperLimit"], quote["lowerLimit"])
        if is_estimate
        else reference_price
    )
    worst_case = worst_unit * qty

    # --- 개발 상한 (명세 검증순서 ⑨) ---
    # 💰 이건 "살 수 있냐"가 아니라 사고 방지 캡이다. 시장가가 실제로 상한가에
    # 체결되면 그만큼 나가므로 worst_case 로 본다. 매도는 나가는 돈이 없어 0.
    check_limits(qty, worst_case if side == "BUY" else 0)

    # --- 잔고 / 보유 ---
    if side == "BUY":
        # 💰 **몇 주 살 수 있는지는 KIS 가 정한다.** 증거금률·대용·재사용금액이
        # 종목과 계좌마다 달라서 현금 ÷ 단가로는 맞출 수 없다. 주문 유형을 그대로
        # 넘겨야 맞는 답이 온다 — 시장가인데 지정가로 물으면 다른 질문의 답이다.
        #
        # 2026-09-23 까지 ORD_DVSN 이 "00" 고정이었고 우리가 상한가 × 수량을
        # 현금과 비교했다. **결과는 KIS 와 같았다** — 시장가는 체결가를 모르니
        # KIS 도 증거금을 상한가로 잡는다(실측: 현재가 285,000 종목에 그 단가를
        # 넣어도 "01" 이면 psbl_qty_calc_unpr 이 상한가 359,000 으로 온다).
        # 맞는 값이었어도 우리가 추정한다는 게 문제였다. 증거금률이 다른 종목에서
        # 어긋나고, KIS 가 규칙을 바꾸면 조용히 틀린다.
        out = (
            await client.inquire_psbl_order(
                symbol,
                reference_price,
                ORD_DVSN_MARKET if is_estimate else ORD_DVSN_LIMIT,
            )
        ).get("output") or {}
        # 💰 max_buy_qty 가 아니라 nrcvb_buy_qty(미수 없는 수량)다. 전자는
        # 대용·재사용금액을 포함해 빚내서 사는 수량이 섞인다.
        buyable = int(float(out.get("nrcvb_buy_qty") or 0))
        cash = int(float(out.get("ord_psbl_cash") or 0))
        if qty > buyable:
            raise ToolError(
                ErrorCode.INSUFFICIENT_FUNDS,
                f"주문 가능 금액이 부족합니다. "
                f"(현금 {cash:,}원으로 {buyable}주까지 가능 / 요청 {qty}주)",
            )
        # 💰 "상한가에 체결되면 현금이 모자랄 수 있다"는 경고는 붙이지 않는다.
        # KIS 가 시장가를 이미 상한가로 계산해 승인한 것이라(실측 2026-09-23)
        # 사실과 다른 안내가 된다.
    else:
        assert holding is not None
        if qty > holding["sellableQty"]:
            raise ToolError(
                ErrorCode.INSUFFICIENT_QTY,
                f"매도 가능 수량은 {holding['sellableQty']}주입니다. "
                f"(보유 {holding['qty']}주 중 미결제분 제외)",
            )

    now = datetime.now(UTC).astimezone()
    draft = {
        "approvalId": str(uuid.uuid4()),
        "env": rc.env,
        "symbol": symbol,
        "name": quote["name"],
        "side": side,
        "qty": qty,
        "orderType": order_type,
        "price": price,
        "estimatedAmount": estimated,
        "isEstimate": is_estimate,
        "referencePrice": reference_price if is_estimate else None,
        "worstCaseAmount": worst_case if is_estimate else None,
        "isFullSell": full_sell,
        "profitLoss": holding["profitLoss"] if holding else None,
        "profitLossRate": holding["profitLossRate"] if holding else None,
        "originUtterance": origin_utterance,
        "expiresAt": (now + DRAFT_TTL).isoformat(timespec="seconds"),
        "warnings": warnings,
    }
    # Redis 에 저장하지 않는다 (2026-09-07 결정). Java 가 콜백으로 받은 값을
    # 그대로 쓰기로 했으므로, 아무도 읽지 않는 키를 쓰는 셈이 된다.
    # → MCP 는 Redis 를 **읽기만** 한다 (토큰, trading:enabled).
    #
    # 💰 대신 `expiresAt` 만료와 `env` 일치 검증은 **Java 가 실행 직전에** 해야 한다.
    #    여기서 TTL 로 강제하던 것을 넘긴 것이다.
    return draft


# 🔒 KIS 주문체결조회 응답에는 개인정보가 들어 있다 — 전화번호·조회 IP·주문자
# 사번·지점번호. 우리가 다루는 API 중 유일하다. **tool 응답에 절대 싣지 않는다.**
# LLM 컨텍스트에 들어가면 그대로 채팅에 노출된다. 아래 to_order() 는 필요한
# 필드만 골라 담는 화이트리스트 방식이라 새 필드가 생겨도 새지 않는다.

# ord_dvsn_cd — 00 지정가 / 01 시장가. 그 밖의 코드값은 미확인이라 원문을 쓴다.
_ORDER_TYPE = {"00": "LIMIT", "01": "MARKET"}
# sll_buy_dvsn_cd — 01 매도 / 02 매수
_SIDE = {"01": "SELL", "02": "BUY"}


def _n(raw: dict[str, Any], key: str) -> int:
    try:
        return int(float(raw.get(key) or 0))
    except (TypeError, ValueError):
        return 0


def derive_status(row: dict[str, Any]) -> str:
    """💰 KIS 는 주문 상태를 단일 필드로 주지 않는다. 조합해서 파생한다.

    **판정 순서가 중요하다.** 취소된 주문도 부분체결이 있을 수 있어서, 체결
    수량부터 보면 취소를 PARTIAL 로 오판한다.

    `cncl_yn` 은 "N" 이 아니라 **빈 문자열**로 온다(실측). "N" 을 기대하면 틀린다.
    """
    if (row.get("cncl_yn") or "").strip() == "Y":
        return "CANCELLED"
    if _n(row, "rjct_qty") > 0:
        return "REJECTED"

    filled, ordered = _n(row, "tot_ccld_qty"), _n(row, "ord_qty")
    if filled <= 0:
        return "PENDING"
    if filled < ordered:
        return "PARTIAL"
    return "FILLED"


def to_order(row: dict[str, Any]) -> dict[str, Any]:
    """KIS inquire-daily-ccld output1 한 줄 → 우리 응답 형태."""
    order_type = _ORDER_TYPE.get(row.get("ord_dvsn_cd") or "", row.get("ord_dvsn_name") or "")
    price = _n(row, "ord_unpr")
    avg = _n(row, "avg_prvs")

    ord_dt, ord_tmd = str(row.get("ord_dt") or ""), str(row.get("ord_tmd") or "")
    ordered_at = None
    if len(ord_dt) == 8:
        hms = ord_tmd.zfill(6)
        d = f"{ord_dt[:4]}-{ord_dt[4:6]}-{ord_dt[6:8]}"
        ordered_at = f"{d}T{hms[:2]}:{hms[2:4]}:{hms[4:6]}+09:00"

    return {
        "orderNo": row.get("odno"),
        # 정정·취소로 갈라진 주문의 원주문. 없으면 빈 문자열로 온다.
        "originalOrderNo": (row.get("orgn_odno") or "").strip() or None,
        "symbol": row.get("pdno"),
        "name": row.get("prdt_name"),
        "side": _SIDE.get(row.get("sll_buy_dvsn_cd") or "", row.get("sll_buy_dvsn_cd_name") or ""),
        "orderType": order_type,
        "orderQty": _n(row, "ord_qty"),
        "filledQty": _n(row, "tot_ccld_qty"),
        "remainQty": _n(row, "rmn_qty"),
        # 💰 시장가 주문은 ord_unpr 이 0 으로 온다. 그대로 내려보내면 LLM 이
        # "0원에 주문하셨네요"라고 말한다.
        "orderPrice": None if order_type == "MARKET" or price <= 0 else price,
        "avgFillPrice": avg or None,
        "filledAmount": _n(row, "tot_ccld_amt"),
        "status": derive_status(row),
        "orderedAt": ordered_at,
    }


@mcp.tool()
@tool_envelope
async def get_order_history(
    ctx: Context,
    days: int = 1,
    status: Literal["ALL", "FILLED", "PENDING"] = "ALL",
) -> dict[str, Any]:
    """주문 내역과 체결 상태를 조회한다.

    "아까 주문한 거 체결됐어", "오늘 뭐 샀지", "미체결 주문 있어" 류의 질문에 쓴다.
    status="PENDING" 이면 아직 체결되지 않은 주문과 일부만 체결된 주문을 준다.

    주문 취소는 이 서비스에서 할 수 없다. 사용자가 증권사 앱에서 직접 취소해야
    한다고 안내한다. 취소했다고 말하지 않는다.

    장이 닫혀 있어도 조회된다.
    """
    rc = extract_context(ctx)
    days = max(1, min(days, 365))
    today = datetime.now(KST).date()
    start = (today - timedelta(days=days - 1)).strftime("%Y%m%d")

    # CCLD_DVSN 으로 KIS 에 필터를 넘길 수 있지만 "00"(전체)로 받아 우리가 거른다.
    # 부분체결 주문을 KIS 가 체결·미체결 중 어느 쪽에 넣는지 확인하지 못했다.
    # 우리 PENDING 은 잔여 수량이 있는 주문(PARTIAL 포함)이므로, 위임했다가
    # 정의가 다르면 **미체결이 조용히 누락된다.** 주문 건수는 많지 않아
    # 전체를 받아 거르는 비용이 작다.
    client = await get_kis_client(rc)
    res = await client.inquire_daily_ccld(start, today.strftime("%Y%m%d"), "00")
    orders = [to_order(r) for r in (res.get("output1") or [])]

    if status == "FILLED":
        orders = [o for o in orders if o["status"] == "FILLED"]
    elif status == "PENDING":
        orders = [o for o in orders if o["status"] in ("PENDING", "PARTIAL")]

    return {"orders": orders}
