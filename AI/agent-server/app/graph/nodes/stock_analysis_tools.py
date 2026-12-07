"""확정된 종목의 추세·투자의견 및 복합 분석 Tool 호출 생성."""

import uuid
from typing import Any

from langchain_core.messages import AIMessage

from app.graph.nodes.stock_guardrail import (
    DEFAULT_OPINION_DAYS,
    DEFAULT_OPINION_LIMIT,
    DEFAULT_TREND_PERIOD,
    has_validated_stock_identity,
    validated_stock_symbol,
)
from app.graph.nodes.stock_quote import (
    build_stock_quote_tool_call,
    should_call_stock_quote,
)
from app.graph.state import GraphState


def should_call_price_history(state: GraphState) -> bool:
    """TREND 요청과 확정된 종목이 모두 있는지 판정한다."""
    intent = state.get("stock_analysis_intent")
    return (
        intent is not None
        and "TREND" in intent.aspects
        and has_validated_stock_identity(state)
    )


def should_call_investment_opinion(state: GraphState) -> bool:
    """OPINION 요청과 확정된 종목이 모두 있는지 판정한다."""
    intent = state.get("stock_analysis_intent")
    return (
        intent is not None
        and "OPINION" in intent.aspects
        and has_validated_stock_identity(state)
    )


def build_price_history_tool_call(state: GraphState) -> dict[str, Any]:
    """기간 기본값을 확정해 get_price_history 호출을 만든다."""
    if not should_call_price_history(state):
        raise ValueError("기간 추세 Tool 호출에는 TREND Intent와 확정된 종목이 필요합니다.")
    intent = state.get("stock_analysis_intent")
    if intent is None:  # should_call_price_history의 타입 축소를 명시한다.
        raise ValueError("기간 추세 Tool 호출에는 TREND Intent가 필요합니다.")
    return {
        "name": "get_price_history",
        "args": {
            "symbol": validated_stock_symbol(state),
            "period": intent.period or DEFAULT_TREND_PERIOD,
        },
        "id": f"call_{uuid.uuid4().hex}",
        "type": "tool_call",
    }


def build_investment_opinion_tool_call(state: GraphState) -> dict[str, Any]:
    """MCP 기본 범위를 명시해 get_investment_opinion 호출을 만든다."""
    if not should_call_investment_opinion(state):
        raise ValueError(
            "투자의견 Tool 호출에는 OPINION Intent와 확정된 종목이 필요합니다."
        )
    return {
        "name": "get_investment_opinion",
        "args": {
            "symbol": validated_stock_symbol(state),
            "days": DEFAULT_OPINION_DAYS,
            "limit": DEFAULT_OPINION_LIMIT,
        },
        "id": f"call_{uuid.uuid4().hex}",
        "type": "tool_call",
    }


def build_stock_analysis_tool_calls(state: GraphState) -> list[dict[str, Any]]:
    """요청한 분석 항목만 고정 순서의 Tool 호출 목록으로 변환한다."""
    calls: list[dict[str, Any]] = []
    if should_call_stock_quote(state):
        calls.append(build_stock_quote_tool_call(state))
    if should_call_price_history(state):
        calls.append(build_price_history_tool_call(state))
    if should_call_investment_opinion(state):
        calls.append(build_investment_opinion_tool_call(state))
    if not calls:
        raise ValueError("종목 분석 Tool 호출에는 분석 항목과 확정된 종목이 필요합니다.")
    return calls


async def stock_analysis_tool_call_node(
    state: GraphState,
) -> dict[str, list[AIMessage]]:
    """복합 요청의 Tool 호출을 한 메시지에 담아 병렬 실행할 수 있게 한다."""
    tool_calls = build_stock_analysis_tool_calls(state)
    return {"messages": [AIMessage(content="", tool_calls=tool_calls)]}
