"""주문 Tool 결과에서 프론트 승인안을 분리한다."""

import json
import logging
from collections.abc import Mapping
from typing import Any

from langchain_core.messages import ToolMessage
from pydantic import ValidationError

from app.graph.state import GraphState
from app.schemas import OrderApproval

logger = logging.getLogger(__name__)


def _json_object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _tool_payload(message: ToolMessage) -> dict[str, Any] | None:
    artifact = getattr(message, "artifact", None)
    if isinstance(artifact, Mapping):
        structured = artifact.get("structured_content")
    else:
        structured = getattr(artifact, "structured_content", None)
    payload = _json_object(structured)
    if payload is not None:
        return payload

    payload = _json_object(message.content)
    if payload is not None:
        return payload

    if isinstance(message.content, list):
        for block in message.content:
            if isinstance(block, dict) and block.get("type") == "text":
                payload = _json_object(block.get("text"))
                if payload is not None:
                    return payload
    return None


async def capture_order_approval(state: GraphState) -> dict[str, OrderApproval]:
    """방금 실행된 create_order_draft의 정상 응답만 approval로 저장한다."""
    for message in reversed(state["messages"]):
        if not isinstance(message, ToolMessage):
            break
        if message.name != "create_order_draft":
            continue

        payload = _tool_payload(message)
        if payload is None or payload.get("ok") is not True:
            return {}

        data = payload.get("data")
        if not isinstance(data, dict):
            return {}
        try:
            return {"approval": OrderApproval.model_validate(data)}
        except ValidationError:
            logger.exception("create_order_draft returned an invalid approval payload")
            return {}
    return {}
