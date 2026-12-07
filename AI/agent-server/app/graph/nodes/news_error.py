"""뉴스 파이프라인의 계약 오류를 사용자 응답과 로그로 분리한다.

뉴스는 MCP Tool처럼 {"ok": false, "error": ...} 봉투를 받는 대신 LLM이 만든 JSON을
파싱하므로 실패가 예외로 나타난다. 그대로 두면 orchestrator를 뚫고 나가므로 노드를
감싸 오류 코드로 바꾸고, 남은 단계는 건너뛴다.
"""

import inspect
import logging
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from app.clients.gms_responses import GMSResponsesError
from app.graph.nodes.news_filter import NewsFilterError
from app.graph.nodes.news_impact import NewsImpactError
from app.graph.nodes.news_search import NewsSearchQueryError
from app.graph.nodes.news_summary import NewsSummaryError
from app.graph.state import GraphState, NewsErrorCode

logger = logging.getLogger(__name__)

NEWS_ERROR_REPLIES: dict[NewsErrorCode, str] = {
    "intent_failed": "뉴스 요청을 이해하지 못했습니다. 찾으시는 뉴스를 다시 말씀해 주세요.",
    "search_failed": "뉴스 검색에 실패했습니다. 잠시 후 다시 시도해 주세요.",
    "invalid_search_result": "뉴스 검색 결과를 해석하지 못했습니다. 잠시 후 다시 시도해 주세요.",
    "summary_failed": "뉴스 요약을 만들지 못했습니다. 잠시 후 다시 시도해 주세요.",
    "impact_failed": "뉴스 영향 분석을 만들지 못했습니다.",
}

# ValidationError와 뉴스 예외는 모두 ValueError 계열이므로 구체적인 것부터 확인한다.
_ERROR_CODES: tuple[tuple[type[Exception], NewsErrorCode], ...] = (
    (NewsFilterError, "invalid_search_result"),
    (NewsSummaryError, "summary_failed"),
    (NewsImpactError, "impact_failed"),
    (NewsSearchQueryError, "intent_failed"),
    (GMSResponsesError, "search_failed"),
    (ValidationError, "intent_failed"),
)

# langgraph의 노드 프로토콜과 build_graph의 주입 파라미터에 맞춰 느슨하게 둔다.
NewsNode = Callable[..., Any]


def news_error_code(exc: Exception) -> NewsErrorCode | None:
    """사용자에게 안내할 수 있는 뉴스 계약 오류인지 판정한다."""
    for error_type, code in _ERROR_CODES:
        if isinstance(exc, error_type):
            return code
    return None


async def _call(node: NewsNode, state: GraphState) -> dict[str, Any]:
    result = node(state)
    if inspect.isawaitable(result):
        result = await result
    return dict(result)


def _log_failure(node: NewsNode, code: NewsErrorCode) -> None:
    # 사용자에게는 일반 문구만 보내고 원인은 로그에만 남긴다.
    logger.exception(
        "news node failed (node=%s, code=%s)",
        getattr(node, "__name__", type(node).__name__),
        code,
    )


def guard_news_entry(node: NewsNode) -> NewsNode:
    """뉴스 흐름의 첫 노드를 감싼다.

    체크포인터에 남은 이전 턴의 오류를 지우므로 건너뛰기 판정을 하지 않는다.
    """

    async def guarded(state: GraphState) -> dict[str, Any]:
        try:
            result = await _call(node, state)
        except Exception as exc:
            code = news_error_code(exc)
            if code is None:
                raise
            _log_failure(node, code)
            return {"news_error": code}
        return {**result, "news_error": None}

    return guarded


def guard_news_node(node: NewsNode) -> NewsNode:
    """앞 단계에서 오류가 났으면 실행하지 않고, 자신의 계약 오류는 코드로 바꾼다."""

    async def guarded(state: GraphState) -> dict[str, Any]:
        if state.get("news_error") is not None:
            return {}
        try:
            return await _call(node, state)
        except Exception as exc:
            code = news_error_code(exc)
            if code is None:
                raise
            _log_failure(node, code)
            return {"news_error": code}

    return guarded
