"""포트폴리오 계약 오류를 사용자 응답과 로그로 분리한다.

Intent 추출은 LLM이 만든 구조화 출력을 검증하므로 실패가 예외로 나타난다. 그대로
두면 orchestrator를 뚫고 나가 사용자에게 5xx가 전달되므로, 진입 노드를 감싸 오류
코드로 바꾸고 계좌 Tool을 호출하지 않은 채 안내 응답으로 끝낸다.
"""

import inspect
import logging
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from app.graph.nodes.portfolio_narrative import PortfolioNarrativeError
from app.graph.state import GraphState, PortfolioErrorCode

logger = logging.getLogger(__name__)

PORTFOLIO_ERROR_REPLIES: dict[PortfolioErrorCode, str] = {
    "INTENT_FAILED": (
        "포트폴리오 요청을 이해하지 못했습니다. "
        "계좌 잔고, 보유 종목 또는 포트폴리오 분석 중 하나를 말씀해 주세요."
    ),
    "TOOL_REQUIRED": "계좌 정보를 안전하게 조회하지 못했습니다. 다시 요청해 주세요.",
    "TOOL_MISMATCH": (
        "요청과 다른 계좌 조회가 감지되어 결과를 표시하지 않았습니다. 다시 요청해 주세요."
    ),
    # MCP가 {"ok": false} 봉투로 돌려준 실패다. 사용자 문구는 MCP가 준 안전한
    # error.message를 그대로 쓰므로 이 값은 표시되지 않는 기본값이다.
    "TOOL_FAILED": "계좌 조회에 실패했습니다. 잠시 후 다시 시도해 주세요.",
    # 검증된 집계 수치는 이미 표시했으므로 설명만 빠졌다고 알린다.
    "NARRATIVE_FAILED": "구성 설명을 만들지 못했습니다. 검증된 집계 결과만 보여드립니다.",
}

# langgraph의 노드 프로토콜과 build_graph의 주입 파라미터에 맞춰 느슨하게 둔다.
PortfolioNode = Callable[..., Any]


async def _call(node: PortfolioNode, state: GraphState) -> dict[str, Any]:
    result = node(state)
    if inspect.isawaitable(result):
        result = await result
    return dict(result)


def guard_portfolio_entry(node: PortfolioNode) -> PortfolioNode:
    """포트폴리오 흐름의 첫 노드를 감싼다.

    체크포인터에 남은 이전 턴의 Intent와 오류를 지우므로 건너뛰기 판정을 하지 않는다.
    사용자 메시지 누락 같은 불변식 위반은 코드 결함이므로 그대로 전파한다.
    """

    async def guarded(state: GraphState) -> dict[str, Any]:
        try:
            result = await _call(node, state)
        except ValidationError:
            # 사용자에게는 일반 문구만 보내고 원인은 로그에만 남긴다.
            logger.exception(
                "portfolio intent extraction failed (node=%s, code=%s)",
                getattr(node, "__name__", type(node).__name__),
                "INTENT_FAILED",
            )
            return {"portfolio_intent": None, "portfolio_error": "INTENT_FAILED"}
        return {**result, "portfolio_error": None}

    return guarded


def guard_portfolio_narrative(node: PortfolioNode) -> PortfolioNode:
    """정성 설명 실패 시 검증된 집계 결과를 보존하고 렌더링으로 진행한다."""

    async def guarded(state: GraphState) -> dict[str, Any]:
        if state.get("portfolio_error") is not None:
            return {}
        try:
            return await _call(node, state)
        except PortfolioNarrativeError:
            logger.exception(
                "portfolio node failed (node=%s, code=%s)",
                getattr(node, "__name__", type(node).__name__),
                "NARRATIVE_FAILED",
            )
            return {"portfolio_error": "NARRATIVE_FAILED", "portfolio_narrative": None}

    return guarded
