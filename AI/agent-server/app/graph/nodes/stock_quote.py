"""확정된 종목의 시세·기본정보 Tool 호출 생성."""

import uuid
from typing import Any

from langchain_core.messages import AIMessage

from app.graph.nodes.stock_guardrail import (
    has_validated_stock_identity,
    validated_stock_symbol,
)
from app.graph.state import GraphState


def should_call_stock_quote(state: GraphState) -> bool:
    """가격 또는 상세 시세 요청과 안전하게 확정된 종목이 모두 있는지 판정한다."""
    intent = state.get("stock_analysis_intent")
    return (
        intent is not None
        and bool({"QUOTE_PRICE", "QUOTE_BASIC"}.intersection(intent.aspects))
        and has_validated_stock_identity(state)
    )


def build_stock_quote_tool_call(state: GraphState) -> dict[str, Any]:
    """검증된 State만 사용해 get_stock_quote 호출 한 건을 만든다."""
    if not should_call_stock_quote(state):
        raise ValueError(
            "시세 Tool 호출에는 QUOTE_PRICE 또는 QUOTE_BASIC Intent와 확정된 종목이 "
            "필요합니다."
        )

    return {
        "name": "get_stock_quote",
        "args": {"symbol": validated_stock_symbol(state)},
        "id": f"call_{uuid.uuid4().hex}",
        "type": "tool_call",
    }


async def stock_quote_tool_call_node(
    state: GraphState,
) -> dict[str, list[AIMessage]]:
    """LLM을 거치지 않고 시세·기본정보 Tool 호출을 메시지로 만든다."""
    tool_call = build_stock_quote_tool_call(state)
    return {"messages": [AIMessage(content="", tool_calls=[tool_call])]}
