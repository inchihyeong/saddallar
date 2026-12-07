"""확정된 Intent와 종목으로 create_order_draft 호출을 LLM 없이 만든다.

Guardrail이 방향·수량·주문유형·지정가 가격을 모두 채웠고 종목도 search_stock으로
확정됐으므로, Tool 인자에 LLM이 정할 값이 남아 있지 않다. LLM을 거치지 않으므로
Tool을 부르지 않고 만든 주문 문구가 대화에 남거나, 사용자가 말하지 않은 수량·가격이
섞여 들어갈 수 없다.

호가단위·상하한가·잔고·매도가능수량 검증은 create_order_draft가 직접 수행하므로
다른 Tool을 먼저 호출하지 않는다.
"""

import logging
import uuid
from collections.abc import Mapping
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

from app.graph.nodes.reply_source import fixed_reply
from app.graph.nodes.stock_search import tool_payload
from app.graph.state import GraphState

logger = logging.getLogger(__name__)

ORDER_DRAFT_FAILED_REPLY = "주문을 준비하지 못했습니다. 잠시 후 다시 시도해 주세요."


def build_order_draft_args(state: GraphState) -> dict[str, Any]:
    """검증된 Intent와 확정된 종목을 create_order_draft 인자로 바꾼다."""
    intent = state.get("order_intent")
    resolved = state.get("order_resolved_stock")
    if intent is None or intent.kind != "CREATE":
        raise ValueError("주문 승인안 생성에는 확정된 CREATE Intent가 필요합니다.")
    if resolved is None:
        raise ValueError("주문 승인안 생성에는 확정된 종목이 필요합니다.")
    if intent.side is None or intent.order_type is None:
        raise ValueError("주문 승인안 생성에는 방향과 주문 유형이 필요합니다.")

    args: dict[str, Any] = {
        "symbol": resolved.symbol,
        "side": intent.side,
        "order_type": intent.order_type,
        "origin_utterance": intent.origin_utterance,
    }
    if intent.quantity == "ALL":
        # 매도 수량은 Tool이 sellableQty로 확정한다. 직접 계산하지 않는다.
        if intent.side != "SELL":
            raise ValueError("전량 매수는 지원하지 않습니다.")
        args["full_sell"] = True
    else:
        if intent.quantity is None:
            raise ValueError("주문 승인안 생성에는 수량이 필요합니다.")
        args["qty"] = intent.quantity
    if intent.order_type == "LIMIT":
        if intent.price is None:
            raise ValueError("지정가 주문에는 가격이 필요합니다.")
        args["price"] = intent.price
    return args


async def order_draft_tool_call_node(state: GraphState) -> dict[str, list[AIMessage]]:
    """승인안 생성 Tool 호출을 코드로 만든다."""
    args = build_order_draft_args(state)
    tool_call = {
        "name": "create_order_draft",
        "args": args,
        "id": f"call_{uuid.uuid4().hex}",
        "type": "tool_call",
    }
    logger.info(
        "order draft tool call (symbol=%s, side=%s, order_type=%s)",
        args["symbol"],
        args["side"],
        args["order_type"],
    )
    return {"messages": [AIMessage(content="", tool_calls=[tool_call])]}


def render_order_draft_error(state: GraphState) -> str:
    """승인안을 만들지 못한 이유를 MCP가 준 안전한 문구로 전달한다."""
    messages = state.get("messages", [])
    last_message = messages[-1] if messages else None
    if not isinstance(last_message, ToolMessage) or last_message.name != "create_order_draft":
        return ORDER_DRAFT_FAILED_REPLY

    payload = tool_payload(last_message)
    if payload is None:
        return ORDER_DRAFT_FAILED_REPLY
    error = payload.get("error")
    if isinstance(error, Mapping):
        message = error.get("message")
        if isinstance(message, str) and message:
            return message
    return ORDER_DRAFT_FAILED_REPLY


async def order_draft_error_node(state: GraphState) -> dict[str, list[AIMessage]]:
    """승인안 생성 실패를 LLM 재호출 없이 사용자에게 전달한다."""
    reply = render_order_draft_error(state)
    logger.warning("order draft rejected (reply=%s)", reply)
    return {"messages": [fixed_reply(reply)]}
