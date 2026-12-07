"""종목 분석 LLM 계약 오류를 사용자 응답용 상태로 변환."""

import inspect
import logging
from collections.abc import Callable
from typing import Any

from app.graph.nodes.stock_analysis_prompt import StockAnalysisPromptError
from app.graph.nodes.stock_comparison import (
    StockPeerCandidatesError,
    cleared_comparison_state,
)
from app.graph.nodes.stock_identification import StockAnalysisIntentError
from app.graph.state import GraphState, StockAnalysisErrorCode

logger = logging.getLogger(__name__)

STOCK_ANALYSIS_ERROR_REPLIES: dict[StockAnalysisErrorCode, str] = {
    "INTENT_FAILED": (
        "종목 분석 요청을 이해하지 못했습니다. 종목명 또는 종목코드와 확인할 항목을 "
        "다시 말씀해 주세요."
    ),
    "INVALID_IDENTITY": "확인되지 않은 종목코드가 감지되어 조회 결과를 표시하지 않았습니다.",
    "INVALID_TOOL_PLAN": "요청과 다른 종목 조회가 감지되어 결과를 표시하지 않았습니다.",
    "PROMPT_FAILED": "정성 분석 설명을 만들지 못했습니다. 검증된 조회 결과만 보여드립니다.",
    "PEER_FAILED": "비슷한 종목 후보를 만들지 못했습니다. 잠시 후 다시 시도해 주세요.",
}

StockNode = Callable[..., Any]


async def _call(node: StockNode, state: GraphState) -> dict[str, Any]:
    result = node(state)
    if inspect.isawaitable(result):
        result = await result
    return dict(result)


def _log_failure(node: StockNode, code: StockAnalysisErrorCode) -> None:
    logger.exception(
        "stock analysis node failed (node=%s, code=%s)",
        getattr(node, "__name__", type(node).__name__),
        code,
    )


def guard_stock_intent(node: StockNode) -> StockNode:
    """Intent 실패 시 이전 턴의 종목 분석 상태를 모두 지운다."""

    async def guarded(state: GraphState) -> dict[str, Any]:
        try:
            return await _call(node, state)
        except StockAnalysisIntentError:
            _log_failure(node, "INTENT_FAILED")
            return {
                "stock_analysis_intent": None,
                "stock_analysis_missing_slots": (),
                "stock_identification_status": "UNRESOLVED",
                "stock_search_candidates": (),
                "resolved_stock": None,
                "stock_identification_error": None,
                "stock_analysis_error": "INTENT_FAILED",
                "stock_quote_result": None,
                "stock_price_history_result": None,
                "stock_investment_opinion_result": None,
                "stock_tool_errors": (),
                "stock_analysis_narrative": None,
                **cleared_comparison_state(),
            }

    return guarded


def guard_stock_peers(node: StockNode) -> StockNode:
    """후보 생성 실패 시 기준 종목 식별 결과는 두고 안내 응답으로 보낸다."""

    async def guarded(state: GraphState) -> dict[str, Any]:
        try:
            return await _call(node, state)
        except StockPeerCandidatesError:
            _log_failure(node, "PEER_FAILED")
            return {
                "stock_analysis_error": "PEER_FAILED",
                "stock_peer_candidate_names": (),
            }

    return guarded


def guard_stock_prompt(node: StockNode) -> StockNode:
    """정성 설명 실패 시 검증된 Tool 결과를 보존하고 Render로 진행한다."""

    async def guarded(state: GraphState) -> dict[str, Any]:
        if state.get("stock_analysis_error") is not None:
            return {}
        try:
            return await _call(node, state)
        except StockAnalysisPromptError:
            _log_failure(node, "PROMPT_FAILED")
            return {
                "stock_analysis_error": "PROMPT_FAILED",
                "stock_analysis_narrative": None,
            }

    return guarded
