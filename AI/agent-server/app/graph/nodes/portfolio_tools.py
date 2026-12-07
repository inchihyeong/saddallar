"""확정된 Intent에 대응하는 계좌 Tool 호출을 LLM 없이 만든다."""

import logging
import uuid

from langchain_core.messages import AIMessage

from app.clients.mcp import PORTFOLIO_INTENT_TOOL_NAME
from app.graph.state import GraphState

logger = logging.getLogger(__name__)


async def portfolio_tool_call_node(state: GraphState) -> dict[str, list[AIMessage]]:
    """Intent 하나에 계좌 Tool 하나를 결정적으로 대응시킨다.

    세 계좌 Tool은 사용자 입력 인자가 없어 LLM이 정할 값이 없다. LLM을 거치지 않으므로
    Tool 미호출·중복 호출이나 근거 없는 계좌 수치가 대화 기록에 남지 않고, Tool 호출
    뒤에는 항상 ToolMessage가 이어져 이후 턴의 LLM 메시지 순서 제약을 지킨다.
    """
    intent = state.get("portfolio_intent")
    if intent is None or intent.kind == "UNKNOWN":
        raise ValueError("포트폴리오 Tool 호출에는 확정된 Intent가 필요합니다.")

    tool_name = PORTFOLIO_INTENT_TOOL_NAME[intent.kind]
    if tool_name is None:
        raise ValueError(f"{intent.kind}에 대응하는 계좌 Tool이 없습니다.")

    tool_call = {
        "name": tool_name,
        "args": {},
        "id": f"call_{uuid.uuid4().hex}",
        "type": "tool_call",
    }
    logger.info("portfolio tool call (kind=%s, tool=%s)", intent.kind, tool_name)
    return {"messages": [AIMessage(content="", tool_calls=[tool_call])]}
