"""검증된 종목 분석 State의 결정적 응답 렌더링 테스트."""

from typing import Any

import pytest
from langchain_core.messages import AIMessage

from app.graph.nodes.stock_error import STOCK_ANALYSIS_ERROR_REPLIES
from app.graph.nodes.stock_render import (
    FALLBACK_CAVEAT,
    render_stock_analysis,
    render_stock_history,
    render_stock_opinion,
    render_stock_quote,
    stock_analysis_render_node,
)
from app.graph.state import (
    GraphState,
    ResolvedStock,
    StockAnalysisIntent,
    StockAnalysisNarrative,
    StockInvestmentOpinionResult,
    StockPriceHistoryResult,
    StockQuoteResult,
    StockSearchCandidate,
    StockToolError,
)


def quote(**overrides: Any) -> StockQuoteResult:
    values: dict[str, Any] = {
        "symbol": "005930",
        "name": "삼성전자",
        "market": "KOSPI",
        "sector": "전기전자",
        "price": 75000,
        "change": 1000,
        "changeRate": 1.35,
        "open": 74200,
        "high": 75500,
        "low": 74000,
        "prevClose": 74000,
        "volume": 12345678,
        "tickSize": 100,
        "upperLimit": 96200,
        "lowerLimit": 51800,
        "per": 15.2,
        "pbr": 1.4,
        "eps": 4934,
        "bps": 53571,
        "high52w": 80000,
        "low52w": 52000,
        "marketCap": 4470000,
        "sharesOutstanding": 5969782550,
        "isHalted": False,
        "isAdminIssue": False,
        "asOf": "2026-09-16T01:00:00+00:00",
    }
    values.update(overrides)
    return StockQuoteResult.model_validate(values)


def history(**overrides: Any) -> StockPriceHistoryResult:
    values: dict[str, Any] = {
        "symbol": "005930",
        "name": "삼성전자",
        "period": "3M",
        "from": "2026-06-16",
        "to": "2026-09-16",
        "dataPoints": 14,
        "startPrice": 68000,
        "endPrice": 75000,
        "change": 7000,
        "changeRate": 10.29,
        "high": 78000,
        "highDate": "2026-09-10",
        "low": 65000,
        "lowDate": "2026-06-20",
        "avgVolume": 11000000,
        "volumeTrend": "증가",
        "trend": "상승",
        "volatility": 1.85,
    }
    values.update(overrides)
    return StockPriceHistoryResult.model_validate(values)


def opinion(**overrides: Any) -> StockInvestmentOpinionResult:
    values: dict[str, Any] = {
        "symbol": "005930",
        "name": "삼성전자",
        "currentPrice": 75000,
        "opinionCount": 2,
        "returned": 2,
        "consensus": {"매수": 2},
        "opinions": [
            {
                "date": "2026-09-15",
                "brokerage": "한국증권",
                "opinion": "BUY",
                "opinionLabel": "매수",
                "prevOpinion": "중립",
                "targetPrice": 90000,
                "gapRate": 20.0,
            },
            {
                "date": "2026-09-10",
                "brokerage": "미래증권",
                "opinion": "BUY",
                "opinionLabel": "매수",
                "prevOpinion": None,
                "targetPrice": 88000,
                "gapRate": 17.33,
            },
        ],
        "asOf": "2026-09-16T01:00:00+00:00",
    }
    values.update(overrides)
    return StockInvestmentOpinionResult.model_validate(values)


def narrative() -> StockAnalysisNarrative:
    return StockAnalysisNarrative(
        overview="검증된 항목을 정성적으로 요약했습니다.",
        quote_comment="거래 정지나 관리종목 상태가 아닙니다.",
        trend_comment="가격 추세는 상승이고 거래량 추세는 증가입니다.",
        opinion_comment="제공된 증권사 의견은 매수로 제시되었습니다.",
        caveats=("조회 데이터는 변동될 수 있으며 투자 판단을 대신하지 않습니다.",),
    )


def resolved_state() -> GraphState:
    return {
        "stock_identification_status": "RESOLVED",
        "resolved_stock": ResolvedStock(
            symbol="005930",
            name="삼성전자",
            market="KOSPI",
            source="SEARCH_RESULT",
        ),
        "stock_search_candidates": (
            StockSearchCandidate(symbol="005930", name="삼성전자", market="KOSPI"),
        ),
        "stock_analysis_error": None,
        "stock_tool_errors": (),
    }


def test_quote_renderer_preserves_all_server_values_and_kst_timestamp() -> None:
    rendered = render_stock_quote(quote(), "거래 상태를 확인했습니다.")

    assert "현재가: 75,000원 (전일 대비 +1,000원, +1.35%)" in rendered
    assert "시가·고가·저가·전일 종가: 74,200원 · 75,500원 · 74,000원 · 74,000원" in rendered
    assert "PER·PBR: 15.2배 · 1.4배" in rendered
    assert "52주 최고·최저: 80,000원 · 52,000원" in rendered
    assert "시가총액·상장주식수: 4,470,000억원 · 5,969,782,550주" in rendered
    assert "기준 시각: 2026-09-16 10:00 KST" in rendered
    assert rendered.endswith("정성 설명: 거래 상태를 확인했습니다.")


def test_quote_renderer_does_not_replace_negative_change_with_absolute_value() -> None:
    rendered = render_stock_quote(quote(change=-1200, changeRate=-1.6))

    assert "전일 대비 -1,200원, -1.6%" in rendered


def test_price_only_request_renders_a_short_answer_without_analysis_sections() -> None:
    state = resolved_state()
    state.update(
        {
            "stock_analysis_intent": StockAnalysisIntent(
                origin_utterance="삼성전자 주식을 살까 하는데 지금 가격 얼마야?",
                stock="삼성전자",
                aspects=("QUOTE_PRICE",),
            ),
            "stock_quote_result": quote(),
            "stock_analysis_narrative": narrative(),
        }
    )

    rendered = render_stock_analysis(state)

    assert rendered == (
        "삼성전자(005930)의 현재가는 75,000원입니다.\n"
        "전일 대비 +1,000원 (+1.35%)입니다.\n"
        "기준 시각: 2026-09-16 10:00 KST"
    )
    for omitted in (
        "종목 분석",
        "PER",
        "거래량",
        "정성 설명",
        "유의사항",
        "추세",
        "증권사 의견",
    ):
        assert omitted not in rendered


def test_history_renderer_uses_server_summary_without_recalculation() -> None:
    rendered = render_stock_history(history())

    assert "기간 추세 (세 달)" in rendered
    assert "2026-06-16 ~ 2026-09-16 (14개 데이터)" in rendered
    assert "시작가·종료가: 68,000원 · 75,000원" in rendered
    assert "기간 등락: +7,000원 (+10.29%)" in rendered
    assert "서버 판정: 가격 상승 · 거래량 증가" in rendered
    assert "일간 등락률 변동성: 1.85%" in rendered


def test_empty_history_renderer_does_not_invent_summary_values() -> None:
    empty = StockPriceHistoryResult.model_validate(
        {
            "symbol": "005930",
            "name": "삼성전자",
            "period": "1M",
            "dataPoints": 0,
        }
    )

    rendered = render_stock_history(empty)

    assert "시세 데이터가 없습니다" in rendered
    assert "시작가" not in rendered
    assert "변동성" not in rendered


def test_opinion_renderer_keeps_consensus_and_each_source_attribution() -> None:
    rendered = render_stock_opinion(opinion())

    assert "기간 전체 컨센서스: 매수 2건" in rendered
    assert "2026-09-15 · 한국증권" in rendered
    assert "증권사 의견: 매수 (원문: BUY) · 이전 의견: 중립" in rendered
    assert "목표주가: 90,000원 · 괴리율: +20.0%" in rendered
    assert "2026-09-10 · 미래증권" in rendered
    assert "기준 시각: 2026-09-16 10:00 KST" in rendered


def test_empty_opinion_renderer_states_that_no_brokerage_opinion_was_found() -> None:
    empty = opinion(opinionCount=0, returned=0, consensus={}, opinions=[])

    rendered = render_stock_opinion(empty)

    assert "증권사 의견을 찾지 못했습니다" in rendered
    assert "목표주가" not in rendered


def test_full_renderer_combines_verified_sections_narrative_and_partial_error() -> None:
    state = resolved_state()
    state.update(
        {
            "stock_quote_result": quote(),
            "stock_price_history_result": history(),
            "stock_investment_opinion_result": opinion(),
            "stock_analysis_narrative": narrative(),
            "stock_tool_errors": (
                StockToolError(
                    tool="get_price_history",
                    kind="TOOL_ERROR",
                    code="UPSTREAM_TIMEOUT",
                    message="증권사 응답이 지연되고 있습니다.",
                    retryable=True,
                ),
            ),
        }
    )

    rendered = render_stock_analysis(state)

    assert rendered.startswith("**삼성전자(005930) 종목 분석**")
    assert "**현재 시세·기본정보**" in rendered
    assert "**기간 추세 (세 달)**" in rendered
    assert "**증권사 투자의견**" in rendered
    assert "**조회하지 못한 항목**" in rendered
    assert "기간 추세: 증권사 응답이 지연되고 있습니다." in rendered
    assert "조회 데이터는 변동될 수 있으며" in rendered


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (
            {"stock_analysis_missing_slots": ("target", "aspects")},
            "종목명 또는 육 자리 종목코드",
        ),
        ({"stock_identification_status": "NOT_FOUND"}, "정확히 일치하는 종목"),
        ({"stock_identification_status": "MISMATCH"}, "서로 일치하지 않습니다"),
        ({"stock_identification_status": "SEARCH_FAILED"}, "종목 검색에 실패"),
        ({"stock_identification_status": "INVALID_RESULT"}, "검색 결과를 확인하지 못했습니다"),
    ],
)
def test_identification_failure_is_rendered_without_analysis_data(
    state: GraphState,
    expected: str,
) -> None:
    assert expected in render_stock_analysis(state)


def test_ambiguous_identification_lists_only_verified_search_candidates() -> None:
    state: GraphState = {
        "stock_identification_status": "AMBIGUOUS",
        "stock_search_candidates": (
            StockSearchCandidate(symbol="005930", name="삼성전자", market="KOSPI"),
            StockSearchCandidate(
                symbol="207940",
                name="삼성바이오로직스",
                market="KOSPI",
            ),
        ),
    }

    rendered = render_stock_analysis(state)

    assert "삼성전자 (005930 · KOSPI)" in rendered
    assert "삼성바이오로직스 (207940 · KOSPI)" in rendered


@pytest.mark.parametrize("error", ["INTENT_FAILED", "INVALID_IDENTITY", "INVALID_TOOL_PLAN"])
def test_fatal_guardrail_error_never_renders_stale_result(error: str) -> None:
    state = resolved_state()
    state.update(
        {
            "stock_analysis_error": error,
            "stock_quote_result": quote(),
        }
    )

    rendered = render_stock_analysis(state)

    assert rendered == STOCK_ANALYSIS_ERROR_REPLIES[error]  # type: ignore[index]
    assert "75,000원" not in rendered


def test_prompt_failure_keeps_deterministic_tool_result() -> None:
    state = resolved_state()
    state.update(
        {
            "stock_analysis_error": "PROMPT_FAILED",
            "stock_quote_result": quote(),
            "stock_analysis_narrative": None,
        }
    )

    rendered = render_stock_analysis(state)

    assert STOCK_ANALYSIS_ERROR_REPLIES["PROMPT_FAILED"] in rendered
    assert "현재가: 75,000원" in rendered
    assert FALLBACK_CAVEAT in rendered


async def test_render_node_appends_one_final_ai_message() -> None:
    state = resolved_state()
    state["stock_quote_result"] = quote()

    update = await stock_analysis_render_node(state)

    [message] = update["messages"]
    assert isinstance(message, AIMessage)
    assert "삼성전자(005930) 종목 분석" in message.text


# --- 장 마감 후 시세 (2026-09-21) --------------------------------------------


def test_marketOpen_필드를_받아들인다() -> None:
    """extra=forbid 라 MCP 가 필드를 추가하면 여기서 안 받으면 응답 전체가 무효다."""
    assert quote(marketOpen=False).market_open is False
    assert quote(marketOpen=True).market_open is True
    assert quote().market_open is None  # 옛 MCP 응답도 그대로 읽힌다


def test_장_마감이면_현재가_대신_종가라고_쓴다() -> None:
    rendered = render_stock_quote(quote(marketOpen=False))

    assert "(장 마감 · 종가 기준)" in rendered
    assert "- 종가: 75,000원" in rendered
    assert "- 현재가:" not in rendered


def test_장중이면_현재가_그대로다() -> None:
    rendered = render_stock_quote(quote(marketOpen=True))
    assert "- 현재가: 75,000원" in rendered
    assert "장 마감" not in rendered


def test_단순_가격_질문도_마감이면_종가로_답한다() -> None:
    state = resolved_state()
    state.update(
        {
            "stock_analysis_intent": StockAnalysisIntent(
                origin_utterance="삼성전자 얼마야", stock="삼성전자", aspects=("QUOTE_PRICE",)
            ),
            "stock_quote_result": quote(marketOpen=False),
            "stock_analysis_narrative": narrative(),
        }
    )

    rendered = render_stock_analysis(state)

    assert rendered.startswith("삼성전자(005930)의 종가는 75,000원입니다. (장 마감)")
    assert "현재가" not in rendered
