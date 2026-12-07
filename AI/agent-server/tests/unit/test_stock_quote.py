"""종목 시세·기본정보 Tool Binding 테스트."""

import pytest

from app.graph.nodes.stock_quote import (
    build_stock_quote_tool_call,
    should_call_stock_quote,
    stock_quote_tool_call_node,
)
from app.graph.state import (
    GraphState,
    ResolvedStock,
    StockAnalysisIntent,
    StockIdentificationStatus,
    StockSearchCandidate,
)

DEFAULT_INTENT = StockAnalysisIntent(
    origin_utterance="삼성전자 현재가와 기본정보 알려줘",
    stock="삼성전자",
    aspects=("QUOTE_BASIC",),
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


def quote_state(
    *,
    stock_analysis_intent: StockAnalysisIntent | None = DEFAULT_INTENT,
    stock_identification_status: StockIdentificationStatus = "RESOLVED",
    resolved_stock: ResolvedStock | None = DEFAULT_RESOLVED_STOCK,
    stock_search_candidates: tuple[StockSearchCandidate, ...] = (DEFAULT_CANDIDATE,),
) -> GraphState:
    return {
        "stock_analysis_intent": stock_analysis_intent,
        "stock_identification_status": stock_identification_status,
        "resolved_stock": resolved_stock,
        "stock_search_candidates": stock_search_candidates,
    }


@pytest.mark.parametrize(
    ("resolved_stock", "stock_intent", "candidates"),
    [
        (
            DEFAULT_RESOLVED_STOCK,
            DEFAULT_INTENT,
            (DEFAULT_CANDIDATE,),
        ),
        (
            ResolvedStock(symbol="005930", source="USER_SYMBOL"),
            StockAnalysisIntent(
                origin_utterance="005930 현재가 알려줘",
                symbol="005930",
                aspects=("QUOTE_PRICE",),
            ),
            (),
        ),
    ],
    ids=["detailed-search-result", "price-only-explicit-symbol"],
)
def test_quote_call_accepts_both_verified_identity_sources(
    resolved_stock: ResolvedStock,
    stock_intent: StockAnalysisIntent,
    candidates: tuple[StockSearchCandidate, ...],
) -> None:
    state = quote_state(
        resolved_stock=resolved_stock,
        stock_analysis_intent=stock_intent,
        stock_search_candidates=candidates,
    )

    assert should_call_stock_quote(state) is True
    assert build_stock_quote_tool_call(state)["args"] == {"symbol": "005930"}


def test_quote_call_rejects_identity_that_conflicts_with_intent() -> None:
    state = quote_state(
        stock_analysis_intent=StockAnalysisIntent(
            origin_utterance="삼성전자 000660 현재가 알려줘",
            stock="삼성전자",
            symbol="000660",
            aspects=("QUOTE_BASIC",),
        ),
        resolved_stock=ResolvedStock(
            symbol="005930",
            name="삼성전자",
            market="KOSPI",
            source="SEARCH_RESULT",
        ),
    )

    assert should_call_stock_quote(state) is False
    with pytest.raises(ValueError):
        build_stock_quote_tool_call(state)


def test_quote_call_contains_only_required_mcp_argument() -> None:
    call = build_stock_quote_tool_call(quote_state())

    assert call["name"] == "get_stock_quote"
    assert call["args"] == {"symbol": "005930"}
    assert call["type"] == "tool_call"
    assert isinstance(call["id"], str)
    assert call["id"].startswith("call_")


@pytest.mark.parametrize(
    "state",
    [
        {},
        quote_state(stock_analysis_intent=None),
        quote_state(
            stock_analysis_intent=StockAnalysisIntent(
                origin_utterance="삼성전자 추세 알려줘",
                stock="삼성전자",
                aspects=("TREND",),
            )
        ),
        quote_state(stock_identification_status="SEARCH_REQUIRED"),
        quote_state(resolved_stock=None),
    ],
    ids=["empty", "missing-intent", "wrong-aspect", "unresolved", "missing-target"],
)
def test_quote_call_rejects_incomplete_or_unrelated_state(state: GraphState) -> None:
    assert should_call_stock_quote(state) is False
    with pytest.raises(ValueError):
        build_stock_quote_tool_call(state)


async def test_quote_tool_call_node_emits_single_deterministic_call() -> None:
    update = await stock_quote_tool_call_node(quote_state())

    assert len(update["messages"]) == 1
    message = update["messages"][0]
    assert message.content == ""
    assert len(message.tool_calls) == 1
    assert message.tool_calls[0]["name"] == "get_stock_quote"
    assert message.tool_calls[0]["args"] == {"symbol": "005930"}
