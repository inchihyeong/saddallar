"""시장 tool — 인사이트 에이전트의 실탄.

v1.1 까지 인사이트 에이전트에 배정할 tool 이 **하나도 없었다.**

💰 **tool 이 없으면 모델이 지어낸다.** "요즘 뭐가 좋아?"에 쓸 tool 이 없으면
소형 모델은 학습 데이터의 낡은 시장 지식으로 답한다. 출처도 시점도 없는 투자
조언이고, 돈이 걸린 경로에서 가장 위험한 환각이다.

`get_investment_opinion` 이 그 자리를 **출처 있는 증권사 의견**으로 바꾼다.
"제 판단"이 아니라 전달이 되므로 책임 소재도 깨끗해진다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from mcp.server.mcpserver import Context

from app.auth import extract_context
from app.clients import get_kis_client, master
from app.envelope import tool_envelope
from app.guards.market import KST, market_is_open
from app.server import mcp

# KIS FID_INPUT_ISCD — 지수와 순위에서 코드 체계가 다르다.
_INDEX_CODE = {"KOSPI": "0001", "KOSDAQ": "1001"}
_MARKET_CODE = {"KOSPI": "0001", "KOSDAQ": "1001", "ALL": "0000"}

# 💰 최소 거래량 하한. 이걸 비우면 거래량이 극히 적은 종목이 등락률 1위로
# 올라오는데, 실제로는 유동성이 없어 사면 안 되는 종목이다.
# "요즘 뜨는 종목"으로 소개되면 사용자가 그걸 산다.
MIN_VOLUME = "100000"


def _i(raw: dict[str, Any], key: str) -> int:
    try:
        return int(float(raw.get(key) or 0))
    except (TypeError, ValueError):
        return 0


def _f(raw: dict[str, Any], key: str) -> float:
    try:
        return float(raw.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def _now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def _ymd(days_ago: int = 0) -> str:
    return (datetime.now(KST) - timedelta(days=days_ago)).strftime("%Y%m%d")


def _fmt_date(ymd: Any) -> str | None:
    s = str(ymd or "")
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 else None


# 투자의견 원문 표기가 섞여 온다 — 실측에서 "Buy" / "BUY" / "매수" 가 같은 필드에
# 들어 있었다. 함께 오는 invt_opnn_cls_code 도 같은 의견에 다른 값이 붙어 신뢰할 수 없다.
#
# 💰 소형 모델이 이걸 세서 "5곳 중 4곳이 매수"를 만들면 틀린다. 라벨 통일과
# 집계를 서버에서 끝낸다. 원문(`opinion`)은 그대로 남겨 출처를 잃지 않는다.
_OPINION_LABEL = {
    "매수": "매수", "적극매수": "매수", "강력매수": "매수",
    "buy": "매수", "strongbuy": "매수", "outperform": "매수", "overweight": "매수",
    "중립": "중립", "보유": "중립",
    "hold": "중립", "neutral": "중립", "marketperform": "중립",
    "매도": "매도", "축소": "매도",
    "sell": "매도", "underperform": "매도", "underweight": "매도",
}  # fmt: skip


def normalize_opinion(raw: Any) -> str | None:
    """'Buy' / 'BUY' / '매수' → '매수'. 모르는 표기는 원문을 그대로 둔다."""
    text = str(raw or "").strip()
    if not text:
        return None
    key = text.lower().replace(" ", "").replace("-", "")
    return _OPINION_LABEL.get(key, text)


@mcp.tool()
@tool_envelope
async def get_market_index(
    ctx: Context,
    index: Literal["KOSPI", "KOSDAQ"] = "KOSPI",
) -> dict[str, Any]:
    """코스피·코스닥 지수와 시장 전체 분위기를 조회한다.

    "코스피 어때", "시장 분위기 어때", "오늘 장 어땠어" 류의 질문에 쓴다.
    개별 종목 시세는 get_stock_quote 를 쓴다.

    지수 등락률뿐 아니라 오른 종목 수와 내린 종목 수를 함께 준다.
    지수는 대형주에 끌려가므로 체감과 다를 때가 많고, 그 간극을 종목 수가 메운다.
    """
    rc = extract_context(ctx)
    client = await get_kis_client(rc)
    market_open = await market_is_open(client)

    res = await client.inquire_index_price(_INDEX_CODE[index])
    out = res.get("output") or {}
    if isinstance(out, list):
        out = out[0] if out else {}

    return {
        "index": index,
        "value": _f(out, "bstp_nmix_prpr"),
        "change": _f(out, "bstp_nmix_prdy_vrss"),
        "changeRate": _f(out, "bstp_nmix_prdy_ctrt"),
        "open": _f(out, "bstp_nmix_oprc"),
        "high": _f(out, "bstp_nmix_hgpr"),
        "low": _f(out, "bstp_nmix_lwpr"),
        "volume": _i(out, "acml_vol"),
        # 시장 폭(breadth) — 지수만으로는 안 보이는 것
        "advancing": _i(out, "ascn_issu_cnt"),
        "declining": _i(out, "down_issu_cnt"),
        "unchanged": _i(out, "stnr_issu_cnt"),
        "limitUp": _i(out, "uplm_issu_cnt"),
        "limitDown": _i(out, "lslm_issu_cnt"),
        "marketOpen": market_open,  # false 면 value 는 종가 지수
        "asOf": _now(),
    }


@mcp.tool()
@tool_envelope
async def get_market_movers(
    ctx: Context,
    market: Literal["KOSPI", "KOSDAQ", "ALL"] = "ALL",
    direction: Literal["UP", "DOWN"] = "UP",
    limit: int = 10,
) -> dict[str, Any]:
    """오늘 많이 오르거나 내린 종목을 조회한다.

    "요즘 뭐가 올라", "많이 빠진 종목 뭐야", "오늘 급등주" 류의 질문에 쓴다.
    특정 종목을 이미 알고 있다면 get_stock_quote 를 쓴다.

    등락률이 높다고 좋은 종목이라는 뜻은 아니다. 추천이 아니라 현재 시장에서
    움직임이 큰 종목 목록일 뿐이라고 설명한다.
    """
    rc = extract_context(ctx)
    client = await get_kis_client(rc)
    market_open = await market_is_open(client)

    limit = max(1, min(limit, 30))
    sort_code = "1" if direction == "DOWN" else "0"
    res = await client.fluctuation(_MARKET_CODE[market], sort_code)

    movers = [
        {
            "symbol": r.get("stck_shrn_iscd"),
            "name": r.get("hts_kor_isnm") or master.name_of(r.get("stck_shrn_iscd") or ""),
            "price": _i(r, "stck_prpr"),
            "change": _i(r, "prdy_vrss"),
            "changeRate": _f(r, "prdy_ctrt"),
            "volume": _i(r, "acml_vol"),
        }
        for r in (res.get("output") or [])
    ]

    # ⚠️ KIS 가 준 data_rank 를 그대로 믿지 않는다. 반환 순서가 prdy_ctrt
    # 내림차순과 일치하지 않고, 무엇을 기준으로 매긴 순위인지 확정하지 못했다.
    # 그대로 내려보내면 "1위"라고 소개한 종목이 2위보다 덜 오른 상황이 생기는데
    # LLM 은 이걸 검증할 방법이 없다. 집계·정렬은 서버에서 끝낸다.
    movers.sort(key=lambda m: m["changeRate"], reverse=(direction == "UP"))
    movers = movers[:limit]
    for i, m in enumerate(movers, 1):
        m["rank"] = i

    return {
        "market": market,
        "direction": direction,
        "count": len(movers),
        "movers": movers,
        "marketOpen": market_open,  # false 면 그날 최종 순위
        "asOf": _now(),
    }


@mcp.tool()
@tool_envelope
async def get_investment_opinion(
    symbol: str,
    ctx: Context,
    days: int = 90,
    limit: int = 10,
) -> dict[str, Any]:
    """증권사 애널리스트의 투자의견과 목표주가를 조회한다.

    "이 종목 전망 어때", "목표주가 얼마야", "증권사 의견 있어" 류의 질문에 쓴다.

    이건 증권사의 의견이지 우리 판단이 아니다. 반드시 증권사명과 날짜를 함께
    말한다. 의견이 없으면 빈 목록이 오며, 그때는 찾지 못했다고 답한다.
    직접 매수나 매도를 권유하지 않는다.

    opinions 는 최신순 limit 건만 담긴다. consensus 는 기간 전체를 집계한
    것이므로 둘의 합이 다를 수 있다. 분포를 말할 때는 consensus 를 쓰고
    목록을 직접 세지 않는다.

    opinion 은 증권사 원문 표기이고 opinionLabel 이 정규화된 값이다.

    장이 닫혀 있어도 조회된다.
    """
    rc = extract_context(ctx)
    days = max(1, min(days, 365))
    limit = max(1, min(limit, 30))

    client = await get_kis_client(rc)
    res = await client.invest_opbysec(symbol, _ymd(days), _ymd())
    rows = res.get("output") or []
    # KIS 가 최신순으로 주는 것으로 보이지만 기대지 않는다. 잘라내는 tool 에서
    # 정렬이 틀리면 **오래된 목표주가가 최신인 것처럼** 보인다.
    rows = sorted(rows, key=lambda r: str(r.get("stck_bsop_date") or ""), reverse=True)

    opinions = [
        {
            "date": _fmt_date(r.get("stck_bsop_date")),
            "brokerage": r.get("mbcr_name"),
            # opinion 은 증권사 원문, opinionLabel 은 정규화한 것. 둘 다 준다.
            "opinion": r.get("invt_opnn"),
            "opinionLabel": normalize_opinion(r.get("invt_opnn")),
            "prevOpinion": r.get("rgbf_invt_opnn"),
            "targetPrice": _i(r, "hts_goal_prc"),
            # 괴리율 — 목표주가가 현재가보다 얼마나 위인지. 서버가 주는 값을 쓴다.
            "gapRate": _f(r, "dprt"),
        }
        for r in rows
    ]

    # 집계는 **자르기 전 전체**로 낸다. 목록만 보고 세면 "최근 10건 중 8건"이
    # 되는데 사용자가 묻는 건 그게 아니다.
    consensus: dict[str, int] = {}
    for o in opinions:
        label = o["opinionLabel"]
        if label:
            consensus[label] = consensus.get(label, 0) + 1

    # 💰 목록만 자른다. 대형주는 의견이 25건씩 쌓이는데 전부 내려보내면
    # 그 JSON 이 이후 모든 LLM 라운드에 재전송된다. 반년 전 목표주가는
    # 이미 의미가 없으므로 최신 것부터 남긴다.
    shown = opinions[:limit]

    first = rows[0] if rows else {}
    return {
        "symbol": symbol,
        "name": first.get("hts_kor_isnm") or master.name_of(symbol),
        "currentPrice": _i(first, "stck_prpr"),
        # opinionCount 는 기간 전체, returned 는 목록에 담은 수
        "opinionCount": len(opinions),
        "returned": len(shown),
        # 의견 분포(기간 전체). LLM 이 목록을 세지 않도록 서버가 집계해서 준다.
        "consensus": consensus,
        "opinions": shown,
        "asOf": _now(),
    }
