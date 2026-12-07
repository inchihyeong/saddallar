"""search_stock 호출 생성과 결과 판정.

종목 분석과 주문이 같은 규칙으로 종목을 확정해야 하므로 여기 한 곳에만 둔다.
어느 한쪽만 느슨해지면 사용자가 말하지 않은 종목을 조회하거나 주문하게 된다.

상태 키는 기능마다 다르므로 이 모듈은 상태를 쓰지 않고 판정 결과만 돌려준다.
"""

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AnyMessage, ToolMessage
from pydantic import ValidationError

from app.graph.state import (
    ResolvedStock,
    StockIdentificationStatus,
    StockSearchCandidate,
)

# 후보를 너무 많이 받으면 되묻는 목록이 길어지고 대화 기록도 커진다.
SEARCH_STOCK_LIMIT = 5


@dataclass(frozen=True)
class SearchResolution:
    """search_stock 응답에서 읽어낸 종목 식별 결과."""

    status: StockIdentificationStatus
    candidates: tuple[StockSearchCandidate, ...] = ()
    resolved: ResolvedStock | None = None
    error: str | None = None


def build_search_stock_call(query: str) -> dict[str, Any]:
    """사용자가 말한 종목명으로 search_stock 호출을 만든다."""
    return {
        "name": "search_stock",
        "args": {"query": query, "limit": SEARCH_STOCK_LIMIT},
        "id": f"call_{uuid.uuid4().hex}",
        "type": "tool_call",
    }


def tool_payload(message: ToolMessage) -> dict[str, Any] | None:
    """MCP adapter가 돌려준 여러 content 형태에서 JSON 객체를 꺼낸다."""
    content = message.content
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
        except (TypeError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    if isinstance(content, Mapping):
        return dict(content)
    if isinstance(content, list) and len(content) == 1:
        item = content[0]
        if isinstance(item, Mapping) and item.get("type") == "text":
            text = item.get("text")
            if isinstance(text, str):
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    return None
                return parsed if isinstance(parsed, dict) else None
    return None


def _resolved_from_candidate(candidate: StockSearchCandidate) -> ResolvedStock:
    return ResolvedStock(
        symbol=candidate.symbol,
        name=candidate.name,
        market=candidate.market,
        source="SEARCH_RESULT",
    )


def resolve_search_candidates(
    message: AnyMessage | None,
    *,
    stock: str | None,
    symbol: str | None = None,
) -> SearchResolution:
    """search_stock 응답을 검증하고 정확히 일치한 종목만 확정한다.

    종목명이 정확히 같은 후보가 하나일 때만 RESOLVED가 된다. 유사 문자열로
    보정하거나 첫 후보를 고르지 않으므로, 여러 종목이 걸리면 AMBIGUOUS로 두고
    호출 측이 사용자에게 되묻는다.

    종목명 없이 코드로 검색했다면 코드가 정확히 같은 후보 하나만 확정한다. 종목명과
    시장을 검색 결과에서 채우기 위한 경로다.
    """
    if stock is None and symbol is None:
        raise ValueError("종목 검색 결과 판정에는 종목명이나 종목코드가 필요합니다.")
    if message is None or not isinstance(message, ToolMessage):
        return SearchResolution("INVALID_RESULT")
    if message.name != "search_stock":
        return SearchResolution("INVALID_RESULT")

    payload = tool_payload(message)
    if payload is None:
        return SearchResolution("INVALID_RESULT")
    if payload.get("ok") is False:
        error = payload.get("error")
        error_message = error.get("message") if isinstance(error, Mapping) else None
        return SearchResolution(
            "SEARCH_FAILED",
            error=error_message if isinstance(error_message, str) else None,
        )
    if payload.get("ok") is not True:
        return SearchResolution("INVALID_RESULT")

    data = payload.get("data")
    raw_candidates = data.get("results") if isinstance(data, Mapping) else None
    if not isinstance(raw_candidates, list):
        return SearchResolution("INVALID_RESULT")
    try:
        candidates = tuple(
            StockSearchCandidate.model_validate(candidate) for candidate in raw_candidates
        )
    except ValidationError:
        return SearchResolution("INVALID_RESULT")
    if len({candidate.symbol for candidate in candidates}) != len(candidates):
        return SearchResolution("INVALID_RESULT")
    if not candidates:
        return SearchResolution("NOT_FOUND")

    if stock is None:
        symbol_matches = tuple(
            candidate for candidate in candidates if candidate.symbol == symbol
        )
        if len(symbol_matches) == 1:
            return SearchResolution(
                "RESOLVED",
                candidates=candidates,
                resolved=_resolved_from_candidate(symbol_matches[0]),
            )
        return SearchResolution("NOT_FOUND", candidates=candidates)

    exact_name_matches = tuple(
        candidate for candidate in candidates if candidate.name == stock
    )
    if symbol is not None:
        # 사용자가 종목명과 코드를 모두 말했다면 둘이 같은 종목을 가리켜야 한다.
        exact_identifier_matches = tuple(
            candidate for candidate in exact_name_matches if candidate.symbol == symbol
        )
        if len(exact_identifier_matches) == 1:
            return SearchResolution(
                "RESOLVED",
                candidates=candidates,
                resolved=_resolved_from_candidate(exact_identifier_matches[0]),
            )
        return SearchResolution("MISMATCH", candidates=candidates)

    if len(exact_name_matches) == 1:
        return SearchResolution(
            "RESOLVED",
            candidates=candidates,
            resolved=_resolved_from_candidate(exact_name_matches[0]),
        )
    return SearchResolution("AMBIGUOUS", candidates=candidates)


def render_candidate_choices(candidates: tuple[StockSearchCandidate, ...]) -> str:
    """되물을 때 보여줄 후보 목록을 만든다."""
    return "\n".join(
        f"- {candidate.name}({candidate.symbol})" for candidate in candidates
    )
