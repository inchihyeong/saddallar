"""종목 기간 추세·투자의견 및 복합 Tool Binding 테스트."""

import pytest

from app.graph.nodes.stock_analysis_tools import (
    DEFAULT_OPINION_DAYS,
    DEFAULT_OPINION_LIMIT,
    DEFAULT_TREND_PERIOD,
    build_investment_opinion_tool_call,
    build_price_history_tool_call,
    build_stock_analysis_tool_calls,
    should_call_investment_opinion,
    should_call_price_history,
    stock_analysis_tool_call_node,
)
from app.graph.state import (
    GraphState,
    ResolvedStock,
    StockAnalysisAspect,
    StockAnalysisIntent,
    StockAnalysisPeriod,
    StockIdentificationStatus,
    StockSearchCandidate,
)

DEFAULT_RESOLVED_STOCK = ResolvedStock(
    symbol="005930",
    name="삼성전자",
    market="KOSPI",
    source="SEARCH_RESULT",
)
DEFAULT_CANDIDATE = StockSearchCandidate(
    symbol="005930",
    name="삼성전자",
    market="KOSPI",
)


def analysis_state(
    aspects: tuple[StockAnalysisAspect, ...],
    *,
    period: StockAnalysisPeriod | None = None,
    stock_identification_status: StockIdentificationStatus = "RESOLVED",
    resolved_stock: ResolvedStock | None = DEFAULT_RESOLVED_STOCK,
    stock_search_candidates: tuple[StockSearchCandidate, ...] = (DEFAULT_CANDIDATE,),
) -> GraphState:
    return {
        "stock_analysis_intent": StockAnalysisIntent(
            origin_utterance="삼성전자 분석해줘",
            stock="삼성전자",
            aspects=aspects,
            period=period,
        ),
        "stock_identification_status": stock_identification_status,
        "resolved_stock": resolved_stock,
        "stock_search_candidates": stock_search_candidates,
    }


@pytest.mark.parametrize("period", ["1W", "1M", "3M", "1Y"])
def test_price_history_preserves_supported_explicit_period(
    period: StockAnalysisPeriod,
) -> None:
    call = build_price_history_tool_call(analysis_state(("TREND",), period=period))

    assert call["name"] == "get_price_history"
    assert call["args"] == {"symbol": "005930", "period": period}


def test_price_history_uses_one_month_when_period_is_omitted() -> None:
    call = build_price_history_tool_call(analysis_state(("TREND",)))

    assert DEFAULT_TREND_PERIOD == "1M"
    assert call["args"] == {"symbol": "005930", "period": "1M"}


def test_investment_opinion_uses_mcp_default_scope_explicitly() -> None:
    call = build_investment_opinion_tool_call(
        analysis_state(("OPINION",), period="1Y")
    )

    assert call["name"] == "get_investment_opinion"
    assert call["args"] == {
        "symbol": "005930",
        "days": DEFAULT_OPINION_DAYS,
        "limit": DEFAULT_OPINION_LIMIT,
    }
    assert DEFAULT_OPINION_DAYS == 90
    assert DEFAULT_OPINION_LIMIT == 10


def test_trend_and_opinion_conditions_are_independent() -> None:
    trend = analysis_state(("TREND",))
    opinion = analysis_state(("OPINION",))

    assert should_call_price_history(trend) is True
    assert should_call_investment_opinion(trend) is False
    assert should_call_price_history(opinion) is False
    assert should_call_investment_opinion(opinion) is True


@pytest.mark.parametrize(
    "state",
    [
        {},
        analysis_state(("QUOTE_BASIC",)),
        analysis_state(("TREND",), stock_identification_status="SEARCH_REQUIRED"),
        analysis_state(("TREND",), resolved_stock=None),
    ],
    ids=["empty", "unrelated-aspect", "unresolved", "missing-target"],
)
def test_trend_call_rejects_incomplete_or_unrelated_state(state: GraphState) -> None:
    assert should_call_price_history(state) is False
    with pytest.raises(ValueError):
        build_price_history_tool_call(state)


@pytest.mark.parametrize(
    "state",
    [
        {},
        analysis_state(("TREND",)),
        analysis_state(("OPINION",), stock_identification_status="AMBIGUOUS"),
        analysis_state(("OPINION",), resolved_stock=None),
    ],
    ids=["empty", "unrelated-aspect", "unresolved", "missing-target"],
)
def test_opinion_call_rejects_incomplete_or_unrelated_state(state: GraphState) -> None:
    assert should_call_investment_opinion(state) is False
    with pytest.raises(ValueError):
        build_investment_opinion_tool_call(state)


@pytest.mark.parametrize(
    ("aspects", "expected_names"),
    [
        (("QUOTE_PRICE",), ["get_stock_quote"]),
        (("QUOTE_BASIC",), ["get_stock_quote"]),
        (("TREND",), ["get_price_history"]),
        (("OPINION",), ["get_investment_opinion"]),
        (
            ("QUOTE_BASIC", "TREND", "OPINION"),
            ["get_stock_quote", "get_price_history", "get_investment_opinion"],
        ),
    ],
)
def test_analysis_plan_contains_only_requested_tools_in_canonical_order(
    aspects: tuple[StockAnalysisAspect, ...],
    expected_names: list[str],
) -> None:
    calls = build_stock_analysis_tool_calls(analysis_state(aspects, period="3M"))

    assert [call["name"] for call in calls] == expected_names
    assert {call["args"]["symbol"] for call in calls} == {"005930"}
    assert len({call["id"] for call in calls}) == len(calls)


def test_analysis_plan_order_does_not_depend_on_intent_aspect_order() -> None:
    calls = build_stock_analysis_tool_calls(
        analysis_state(("OPINION", "QUOTE_BASIC", "TREND"))
    )

    assert [call["name"] for call in calls] == [
        "get_stock_quote",
        "get_price_history",
        "get_investment_opinion",
    ]


def test_analysis_plan_rejects_missing_aspects_or_unresolved_stock() -> None:
    with pytest.raises(ValueError):
        build_stock_analysis_tool_calls(analysis_state(()))
    with pytest.raises(ValueError):
        build_stock_analysis_tool_calls(
            analysis_state(("TREND",), stock_identification_status="NOT_FOUND")
        )


async def test_analysis_tool_node_emits_composite_calls_in_one_message() -> None:
    update = await stock_analysis_tool_call_node(
        analysis_state(("QUOTE_BASIC", "TREND", "OPINION"), period="3M")
    )

    assert len(update["messages"]) == 1
    message = update["messages"][0]
    assert message.content == ""
    assert [call["name"] for call in message.tool_calls] == [
        "get_stock_quote",
        "get_price_history",
        "get_investment_opinion",
    ]
    assert message.tool_calls[1]["args"]["period"] == "3M"
