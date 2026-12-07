"""종목 분석 LLM 오류의 상태 변환 테스트."""

from typing import Any

import pytest

from app.graph.nodes.stock_analysis_prompt import StockAnalysisPromptError
from app.graph.nodes.stock_error import guard_stock_intent, guard_stock_prompt
from app.graph.nodes.stock_identification import StockAnalysisIntentError
from app.graph.state import GraphState, ResolvedStock, StockQuoteResult


def quote() -> StockQuoteResult:
    return StockQuoteResult.model_validate(
        {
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
            "asOf": "2026-09-16T10:00:00+09:00",
        }
    )


async def test_intent_error_clears_all_previous_stock_state() -> None:
    async def failed(state: GraphState) -> GraphState:
        raise StockAnalysisIntentError("모델 실패")

    state: GraphState = {
        "stock_identification_status": "RESOLVED",
        "resolved_stock": ResolvedStock(symbol="005930", source="USER_SYMBOL"),
        "stock_quote_result": quote(),
    }

    update = await guard_stock_intent(failed)(state)

    assert update["stock_analysis_error"] == "INTENT_FAILED"
    assert update["resolved_stock"] is None
    assert update["stock_quote_result"] is None
    assert update["stock_analysis_narrative"] is None


async def test_prompt_error_keeps_tool_results_in_existing_state() -> None:
    async def failed(state: GraphState) -> GraphState:
        raise StockAnalysisPromptError("구조화 출력 실패")

    state: GraphState = {"stock_quote_result": quote()}

    update = await guard_stock_prompt(failed)(state)

    assert update == {
        "stock_analysis_error": "PROMPT_FAILED",
        "stock_analysis_narrative": None,
    }
    assert state["stock_quote_result"] is not None


async def test_prompt_guard_skips_when_fatal_error_already_exists() -> None:
    calls: list[Any] = []

    async def node(state: GraphState) -> GraphState:
        calls.append(state)
        return {}

    update = await guard_stock_prompt(node)({"stock_analysis_error": "INVALID_TOOL_PLAN"})

    assert update == {}
    assert calls == []


async def test_unexpected_programming_error_is_not_hidden() -> None:
    async def failed(state: GraphState) -> GraphState:
        raise RuntimeError("unexpected")

    with pytest.raises(RuntimeError, match="unexpected"):
        await guard_stock_prompt(failed)({})
