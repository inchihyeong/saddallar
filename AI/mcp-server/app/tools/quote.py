"""시세·기본정보 tool.

`get_stock_price` 와 `get_stock_info` 를 합친 것이다 — 둘이 **같은 KIS 응답
하나**에서 나오므로, 나누면 KIS 호출은 그대로인데 LLM 라운드만 1회 늘어난다.
"""

from datetime import UTC, datetime
from typing import Any, Literal

from mcp.server.mcpserver import Context

from app.auth import extract_context
from app.calculators.history import period_range, summarize
from app.clients import get_kis_client, master
from app.envelope import tool_envelope
from app.guards.market import KST, market_is_open
from app.server import mcp

# prdy_vrss_sign — 1 상한 / 2 상승 / 3 보합 / 4 하한 / 5 하락
_FALLING = {"4", "5"}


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


def to_quote(out: dict[str, Any], symbol: str) -> dict[str, Any]:
    """KIS inquire-price 응답 → 우리 응답 형태.

    실연동으로 바꿔도 이 함수는 그대로 쓴다.
    """
    change = abs(_i(out, "prdy_vrss"))
    if str(out.get("prdy_vrss_sign", "")) in _FALLING:
        change = -change

    # 💰 관리종목(mang_issu_cls_code)은 **거래정지가 아니다.** 여기 넣으면 안 된다.
    #
    # 2026-09-11 실측 — CMG제약(058820)이 mang_issu_cls_code='Y', temp_stop_yn='N',
    # iscd_stat_cls_code='51'(관리종목) 이었고, 이 계좌가 09-07 에 그 종목을 사고
    # 팔아 **둘 다 체결**됐다. 합쳐 판정하면 실제로 거래되는 종목을 "거래가 정지된
    # 종목입니다"로 막고, LLM 이 사용자에게 그렇게 말한다.
    #
    # 관리종목은 isAdminIssue 로 따로 내려가고 create_order_draft 가 경고를 붙인다.
    # 막는 건 임시정지(temp_stop_yn)와 정리매매(sltr_yn)뿐이다.
    halted = out.get("temp_stop_yn") == "Y" or out.get("sltr_yn") == "Y"

    return {
        "symbol": symbol,
        "name": master.name_of(symbol),
        "market": out.get("rprs_mrkt_kor_name"),
        "sector": out.get("bstp_kor_isnm"),
        # 시세
        "price": _i(out, "stck_prpr"),
        "change": change,
        "changeRate": _f(out, "prdy_ctrt"),
        "open": _i(out, "stck_oprc"),
        "high": _i(out, "stck_hgpr"),
        "low": _i(out, "stck_lwpr"),
        "prevClose": _i(out, "stck_sdpr"),
        "volume": _i(out, "acml_vol"),
        # 주문 제약 — 호가단위는 KIS가 직접 준다
        "tickSize": _i(out, "aspr_unit"),
        "upperLimit": _i(out, "stck_mxpr"),
        "lowerLimit": _i(out, "stck_llam"),
        # 기본정보
        "per": _f(out, "per"),
        "pbr": _f(out, "pbr"),
        "eps": _i(out, "eps"),
        "bps": _i(out, "bps"),
        "high52w": _i(out, "w52_hgpr"),
        "low52w": _i(out, "w52_lwpr"),
        "marketCap": _i(out, "hts_avls"),
        "sharesOutstanding": _i(out, "lstn_stcn"),
        # 상태
        "isHalted": halted,
        "isAdminIssue": (out.get("mang_issu_cls_code") or "N") != "N",
        "asOf": datetime.now(UTC).astimezone().isoformat(timespec="seconds"),
    }


@mcp.tool()
@tool_envelope
async def get_stock_quote(symbol: str, ctx: Context) -> dict[str, Any]:
    """종목 하나의 현재 시세와 기본정보를 함께 조회한다.

    현재가·등락률·거래량뿐 아니라 PER·PBR·52주 최고/최저·시가총액까지 한 번에
    돌려준다. 한 종목에 대한 질문은 전부 이 tool 하나로 답한다.

    주문 전에 호출하면 tickSize(호가단위)·upperLimit(상한가)·lowerLimit(하한가)를
    받을 수 있어 유효한 가격을 제안할 수 있다.

    장이 닫혀 있어도 조회된다. marketOpen 이 false 면 price 는 직전 거래일 종가이므로
    "현재가"가 아니라 "종가"라고 말한다.

    symbol 은 6자리 종목코드다. 종목명만 안다면 search_stock 을 먼저 쓴다.
    """
    rc = extract_context(ctx)
    # 💰 클라이언트를 먼저 만든다. 실연동에서 여기서 인증정보를 한 번 로드하고
    # 아래 호출들이 그걸 공유한다 — 호출마다 만들면 DB·Redis 를 매번 왕복한다.
    client = await get_kis_client(rc)
    # 장이 닫혀도 막지 않는다. KIS 가 종가를 주고, 사용자는 "얼마야"에 종가라도 들어야 한다.
    # marketOpen 이 false 면 price 는 종가다 — LLM 이 "현재가" 대신 "종가"라고 말할 근거.
    market_open = await market_is_open(client)
    res = await client.inquire_price(symbol)
    return {**to_quote(res.get("output") or {}, symbol), "marketOpen": market_open}


@mcp.tool()
@tool_envelope
async def get_price_history(
    symbol: str,
    ctx: Context,
    period: Literal["1W", "1M", "3M", "1Y"] = "1M",
) -> dict[str, Any]:
    """종목의 기간별 시세 흐름을 조회한다. 추세·고점·저점·변동성을 준다.

    "최근 일주일 어땠어", "한 달 추세가 어때", "많이 떨어진 거야" 류의 질문에 쓴다.
    지금 가격만 필요하면 get_stock_quote 를 쓴다.

    일별 시세 목록은 주지 않는다. 기간 전체를 요약한 값만 준다.
    changeRate·trend·volatility 는 서버가 계산해서 주므로 직접 계산하지 말고
    받은 값을 그대로 쓴다.

    장이 닫혀 있어도 조회된다. 과거 데이터이기 때문이다.
    """
    rc = extract_context(ctx)
    start, end, code = period_range(period, datetime.now(KST).date())
    client = await get_kis_client(rc)
    res = await client.inquire_daily_chart(symbol, start, end, code)

    summary = summarize(res.get("output2") or [], period)
    head = res.get("output1") or {}
    return {
        "symbol": symbol,
        # 💡 기간별시세 응답에는 종목명이 있다. 현재가 응답과 달리 마스터 조인이
        # 필요 없지만, 값이 비는 경우를 대비해 마스터를 fallback 으로 둔다.
        "name": head.get("hts_kor_isnm") or master.name_of(symbol),
        **summary,
    }
