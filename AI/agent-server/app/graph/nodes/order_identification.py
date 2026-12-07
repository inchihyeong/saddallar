"""주문 대상 종목을 search_stock으로 확정한다.

종목명을 코드로 바꾸는 일에는 사용자가 정할 값이 없으므로 LLM을 거치지 않는다.
LLM이 검색 호출 여부를 판단하면 추론이 한 번 더 들고, 외운 종목코드로 검색을
건너뛸 수도 있다. 주문은 틀린 종목코드가 곧바로 돈으로 이어지므로 코드가
직접 호출하고 결과를 검증한다.
"""

import logging

from langchain_core.messages import AIMessage

from app.graph.nodes.reply_source import fixed_reply
from app.graph.nodes.stock_search import (
    build_search_stock_call,
    render_candidate_choices,
    resolve_search_candidates,
)
from app.graph.state import GraphState, ResolvedStock, StockIdentificationStatus

logger = logging.getLogger(__name__)

ORDER_STOCK_REQUIRED_REPLY = "주문할 종목을 말씀해 주세요."
ORDER_SEARCH_FAILED_REPLY = "종목을 조회하지 못했습니다. 잠시 후 다시 시도해 주세요."


def order_identification_status(state: GraphState) -> StockIdentificationStatus:
    return state.get("order_identification_status", "UNRESOLVED")


def has_resolved_order_stock(state: GraphState) -> bool:
    """주문 Tool을 호출해도 되는 종목이 확정됐는지 판정한다."""
    return (
        order_identification_status(state) == "RESOLVED"
        and state.get("order_resolved_stock") is not None
    )


def _update(
    resolution_status: StockIdentificationStatus,
    *,
    candidates=(),
    resolved=None,
    error: str | None = None,
) -> dict:
    return {
        "order_identification_status": resolution_status,
        "order_search_candidates": candidates,
        "order_resolved_stock": resolved,
        "order_identification_error": error,
    }


async def order_search_tool_call_node(state: GraphState) -> dict:
    """주문 Intent의 종목명으로 search_stock 호출을 결정적으로 만든다."""
    intent = state.get("order_intent")
    if intent is None or intent.stock is None:
        raise ValueError("종목 검색 Tool 호출에는 종목명이 포함된 주문 Intent가 필요합니다.")

    logger.info("order stock search (query=%s)", intent.stock)
    return {
        "messages": [AIMessage(content="", tool_calls=[build_search_stock_call(intent.stock)])],
        # 이전 턴에 확정한 종목이 이번 주문에 남지 않도록 지운다.
        **_update("SEARCH_REQUIRED"),
    }


async def order_search_result_node(state: GraphState) -> dict:
    """search_stock 응답을 검증하고 정확히 일치한 종목만 확정한다."""
    intent = state.get("order_intent")
    if intent is None or intent.stock is None:
        raise ValueError("종목 검색 결과 처리에는 종목명이 포함된 주문 Intent가 필요합니다.")

    messages = state.get("messages", [])
    resolution = resolve_search_candidates(
        messages[-1] if messages else None,
        stock=intent.stock,
        symbol=intent.symbol,
    )
    logger.info(
        "order stock identification (query=%s, status=%s, candidates=%s)",
        intent.stock,
        resolution.status,
        len(resolution.candidates),
    )
    return _update(
        resolution.status,
        candidates=resolution.candidates,
        resolved=resolution.resolved,
        error=resolution.error,
    )


def render_order_identification_reply(state: GraphState) -> str:
    """종목을 확정하지 못한 이유를 사용자가 다음 행동을 알 수 있는 문구로 바꾼다.

    유사한 종목을 임의로 고르면 요청하지 않은 종목을 주문하게 되므로, 후보를
    보여 주고 사용자가 직접 고르게 한다.
    """
    intent = state.get("order_intent")
    if intent is None or intent.stock is None:
        return ORDER_STOCK_REQUIRED_REPLY

    status = order_identification_status(state)
    candidates = state.get("order_search_candidates", ())

    if status == "NOT_FOUND":
        return (
            f"'{intent.stock}'와 일치하는 종목을 찾지 못했습니다. "
            "종목명을 정확히 입력하시거나 6자리 종목코드를 말씀해 주세요."
        )
    if status in ("AMBIGUOUS", "MISMATCH") and candidates:
        head = (
            f"'{intent.stock}'로 검색된 종목이 여러 개입니다."
            if status == "AMBIGUOUS"
            else f"'{intent.stock}'와 말씀하신 종목코드가 서로 다른 종목을 가리킵니다."
        )
        return (
            f"{head} 어느 종목으로 주문할지 알려 주세요.\n"
            f"{render_candidate_choices(candidates)}"
        )
    if status == "SEARCH_FAILED":
        error = state.get("order_identification_error")
        return error if isinstance(error, str) and error else ORDER_SEARCH_FAILED_REPLY
    return ORDER_SEARCH_FAILED_REPLY


async def order_identification_reply_node(state: GraphState) -> dict[str, list[AIMessage]]:
    """종목이 확정되지 않은 주문을 Tool 호출 없이 안내로 종료한다."""
    return {"messages": [fixed_reply(render_order_identification_reply(state))]}


async def order_user_symbol_node(state: GraphState) -> dict:
    """사용자가 직접 말한 6자리 종목코드를 검색 없이 주문 대상으로 삼는다.

    사용자가 고른 값이므로 추측이 아니다. 종목명은 알 수 없으므로 비워 두고,
    확인 문구의 종목명은 create_order_draft 응답이 채운다.
    """
    intent = state.get("order_intent")
    if intent is None or intent.symbol is None:
        raise ValueError("종목코드 확정에는 사용자가 말한 종목코드가 필요합니다.")

    logger.info("order stock from user symbol (symbol=%s)", intent.symbol)
    return _update(
        "RESOLVED",
        resolved=ResolvedStock(symbol=intent.symbol, source="USER_SYMBOL"),
    )
