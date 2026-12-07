"""종목코드 출처와 종목 분석 MCP 결과 계약 검증."""

import json
from collections.abc import Mapping
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import ValidationError

from app.graph.state import (
    GraphState,
    StockAnalysisIntent,
    StockAnalysisToolName,
    StockInvestmentOpinionResult,
    StockPriceHistoryResult,
    StockQuoteResult,
    StockToolError,
    StockToolErrorKind,
)

DEFAULT_TREND_PERIOD = "1M"
DEFAULT_OPINION_DAYS = 90
DEFAULT_OPINION_LIMIT = 10

INVALID_IDENTITY_MESSAGE = "확인되지 않은 종목코드가 감지되어 조회를 중단했습니다."
INVALID_TOOL_PLAN_MESSAGE = "요청과 다른 종목 조회가 감지되어 결과를 사용하지 않았습니다."
INVALID_TOOL_RESULT_MESSAGE = "종목 분석 결과 형식을 확인할 수 없습니다."
MISSING_TOOL_RESULT_MESSAGE = "요청한 종목 분석 결과를 받지 못했습니다."

_ASPECT_TO_TOOL: dict[str, StockAnalysisToolName] = {
    "QUOTE_PRICE": "get_stock_quote",
    "QUOTE_BASIC": "get_stock_quote",
    "TREND": "get_price_history",
    "OPINION": "get_investment_opinion",
}
_CANONICAL_TOOL_ORDER: tuple[StockAnalysisToolName, ...] = (
    "get_stock_quote",
    "get_price_history",
    "get_investment_opinion",
)


class StockIdentityGuardrailError(ValueError):
    """resolved_stock의 코드 출처를 State에서 입증할 수 없음."""


def validated_stock_symbol(state: GraphState) -> str:
    """사용자 입력 또는 search_stock 결과로 출처가 입증된 코드만 반환한다."""
    intent = state.get("stock_analysis_intent")
    resolved = state.get("resolved_stock")
    if (
        intent is None
        or resolved is None
        or state.get("stock_identification_status") != "RESOLVED"
    ):
        raise StockIdentityGuardrailError(INVALID_IDENTITY_MESSAGE)

    if resolved.source == "USER_SYMBOL":
        if (
            intent.stock is not None
            or intent.symbol != resolved.symbol
            or resolved.name is not None
            or resolved.market is not None
        ):
            raise StockIdentityGuardrailError(INVALID_IDENTITY_MESSAGE)
        return resolved.symbol

    if resolved.source == "SEARCH_RESULT":
        candidates = state.get("stock_search_candidates", ())
        matched = [
            candidate
            for candidate in candidates
            if candidate.symbol == resolved.symbol
            and candidate.name == resolved.name
            and candidate.market == resolved.market
        ]
        if (
            len(matched) != 1
            or intent.stock != resolved.name
            or (intent.symbol is not None and intent.symbol != resolved.symbol)
        ):
            raise StockIdentityGuardrailError(INVALID_IDENTITY_MESSAGE)
        return resolved.symbol

    raise StockIdentityGuardrailError(INVALID_IDENTITY_MESSAGE)


def has_validated_stock_identity(state: GraphState) -> bool:
    """종목코드 출처를 입증할 수 있는지 예외 없이 판정한다."""
    try:
        validated_stock_symbol(state)
    except StockIdentityGuardrailError:
        return False
    return True


def expected_stock_analysis_tools(
    intent: StockAnalysisIntent,
) -> tuple[StockAnalysisToolName, ...]:
    """Intent 분석 항목을 중복 없는 고정 순서 Tool 목록으로 바꾼다."""
    requested = {_ASPECT_TO_TOOL[aspect] for aspect in intent.aspects}
    return tuple(name for name in _CANONICAL_TOOL_ORDER if name in requested)


def _tool_payload(message: ToolMessage) -> dict[str, Any] | None:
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


def latest_tool_plan(state: GraphState) -> tuple[int, AIMessage] | None:
    """가장 최근 Tool 호출 메시지와 그 위치. 결과 메시지는 이 위치 뒤에서만 찾는다."""
    messages = state.get("messages", [])
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(message, AIMessage) and message.tool_calls:
            return index, message
    return None


def expected_tool_args(
    tool: StockAnalysisToolName,
    *,
    symbol: str,
    intent: StockAnalysisIntent,
) -> dict[str, Any]:
    """Tool 호출 생성과 결과 검증이 같은 기본값을 쓰도록 인자를 한곳에서 정한다."""
    if tool == "get_stock_quote":
        return {"symbol": symbol}
    if tool == "get_price_history":
        return {"symbol": symbol, "period": intent.period or DEFAULT_TREND_PERIOD}
    return {
        "symbol": symbol,
        "days": DEFAULT_OPINION_DAYS,
        "limit": DEFAULT_OPINION_LIMIT,
    }


def _plan_matches_contract(
    plan: AIMessage,
    *,
    expected_tools: tuple[StockAnalysisToolName, ...],
    symbol: str,
    intent: StockAnalysisIntent,
) -> bool:
    calls = plan.tool_calls
    names = [call.get("name") for call in calls]
    call_ids = [call.get("id") for call in calls]
    if (
        len(calls) != len(expected_tools)
        or len(set(names)) != len(names)
        or set(names) != set(expected_tools)
        or any(not isinstance(call_id, str) or not call_id for call_id in call_ids)
        or len(set(call_ids)) != len(call_ids)
    ):
        return False

    for call in calls:
        name = call.get("name")
        if name not in expected_tools:
            return False
        if call.get("args") != expected_tool_args(name, symbol=symbol, intent=intent):
            return False
    return True


def _error(
    tool: str,
    kind: StockToolErrorKind,
    message: str,
    *,
    code: str | None = None,
    retryable: bool = False,
) -> StockToolError:
    return StockToolError(
        tool=tool,
        kind=kind,
        code=code,
        message=message,
        retryable=retryable,
    )


def _mcp_error(tool: StockAnalysisToolName, payload: Mapping[str, Any]) -> StockToolError:
    error = payload.get("error")
    if not isinstance(error, Mapping):
        return _error(tool, "INVALID_RESULT", INVALID_TOOL_RESULT_MESSAGE)
    code = error.get("code")
    message = error.get("message")
    retryable = error.get("retryable")
    if (
        not isinstance(code, str)
        or not code.strip()
        or not isinstance(message, str)
        or not message.strip()
        or not isinstance(retryable, bool)
    ):
        return _error(tool, "INVALID_RESULT", INVALID_TOOL_RESULT_MESSAGE)
    return _error(
        tool,
        "TOOL_ERROR",
        message,
        code=code,
        retryable=retryable,
    )


StockToolResult = StockQuoteResult | StockPriceHistoryResult | StockInvestmentOpinionResult


def _validated_result(tool: StockAnalysisToolName, data: Any) -> StockToolResult:
    if tool == "get_stock_quote":
        return StockQuoteResult.model_validate(data)
    if tool == "get_price_history":
        return StockPriceHistoryResult.model_validate(data)
    return StockInvestmentOpinionResult.model_validate(data)


def parse_stock_tool_message(
    tool: StockAnalysisToolName,
    message: ToolMessage,
    *,
    symbol: str,
    args: Mapping[str, Any],
) -> StockToolResult | StockToolError:
    """Tool 응답 한 건을 계약대로 검증해 결과나 사용자에게 보여줄 오류로 바꾼다.

    요청한 종목코드와 기간이 응답과 다르면 형식이 맞아도 결과로 쓰지 않는다.
    """
    payload = _tool_payload(message)
    if payload is None:
        return _error(tool, "INVALID_RESULT", INVALID_TOOL_RESULT_MESSAGE)
    if payload.get("ok") is False:
        return _mcp_error(tool, payload)
    if payload.get("ok") is not True or not isinstance(payload.get("data"), Mapping):
        return _error(tool, "INVALID_RESULT", INVALID_TOOL_RESULT_MESSAGE)

    try:
        result = _validated_result(tool, payload["data"])
    except ValidationError:
        return _error(tool, "INVALID_RESULT", INVALID_TOOL_RESULT_MESSAGE)
    if result.symbol != symbol:
        return _error(tool, "INVALID_RESULT", INVALID_TOOL_RESULT_MESSAGE)
    if isinstance(result, StockPriceHistoryResult) and result.period != args.get("period"):
        return _error(tool, "INVALID_RESULT", INVALID_TOOL_RESULT_MESSAGE)
    return result


def missing_tool_result_error(tool: StockAnalysisToolName) -> StockToolError:
    """호출한 Tool의 응답이 없거나 둘 이상일 때의 오류."""
    return _error(tool, "MISSING_RESULT", MISSING_TOOL_RESULT_MESSAGE)


def _cleared_result_state() -> GraphState:
    return {
        "stock_analysis_error": None,
        "stock_quote_result": None,
        "stock_price_history_result": None,
        "stock_investment_opinion_result": None,
        "stock_tool_errors": (),
        "stock_analysis_narrative": None,
    }


def validate_stock_tool_results(state: GraphState) -> GraphState:
    """최신 종목 분석 Tool 호출과 결과를 검증해 안전한 데이터만 State에 남긴다."""
    update = _cleared_result_state()
    try:
        symbol = validated_stock_symbol(state)
    except StockIdentityGuardrailError:
        update["stock_analysis_error"] = "INVALID_IDENTITY"
        update["stock_tool_errors"] = (
            _error("stock_identity", "INVALID_RESULT", INVALID_IDENTITY_MESSAGE),
        )
        return update

    intent = state.get("stock_analysis_intent")
    if intent is None:
        update["stock_analysis_error"] = "INVALID_IDENTITY"
        return update
    expected_tools = expected_stock_analysis_tools(intent)
    latest_plan = latest_tool_plan(state)
    if not expected_tools or latest_plan is None:
        update["stock_analysis_error"] = "INVALID_TOOL_PLAN"
        update["stock_tool_errors"] = (
            _error("stock_analysis", "MISSING_RESULT", MISSING_TOOL_RESULT_MESSAGE),
        )
        return update

    plan_index, plan = latest_plan
    if not _plan_matches_contract(
        plan,
        expected_tools=expected_tools,
        symbol=symbol,
        intent=intent,
    ):
        update["stock_analysis_error"] = "INVALID_TOOL_PLAN"
        update["stock_tool_errors"] = (
            _error("stock_analysis", "UNEXPECTED_TOOL", INVALID_TOOL_PLAN_MESSAGE),
        )
        return update

    calls_by_name = {call["name"]: call for call in plan.tool_calls}
    expected_ids = {call["id"] for call in plan.tool_calls}
    result_messages = [
        message
        for message in state.get("messages", [])[plan_index + 1 :]
        if isinstance(message, ToolMessage)
    ]
    if any(message.tool_call_id not in expected_ids for message in result_messages):
        update["stock_analysis_error"] = "INVALID_TOOL_PLAN"
        update["stock_tool_errors"] = (
            _error("stock_analysis", "UNEXPECTED_TOOL", INVALID_TOOL_PLAN_MESSAGE),
        )
        return update

    errors: list[StockToolError] = []
    for tool in expected_tools:
        call = calls_by_name[tool]
        matching_messages = [
            message
            for message in result_messages
            if message.tool_call_id == call["id"] and message.name == tool
        ]
        if len(matching_messages) != 1:
            errors.append(missing_tool_result_error(tool))
            continue

        result = parse_stock_tool_message(
            tool,
            matching_messages[0],
            symbol=symbol,
            args=call["args"],
        )
        if isinstance(result, StockToolError):
            errors.append(result)
        elif isinstance(result, StockQuoteResult):
            update["stock_quote_result"] = result
        elif isinstance(result, StockPriceHistoryResult):
            update["stock_price_history_result"] = result
        else:
            update["stock_investment_opinion_result"] = result

    update["stock_tool_errors"] = tuple(errors)
    return update


async def stock_result_guardrail_node(state: GraphState) -> GraphState:
    """LangGraph 노드 형태로 종목 분석 Tool 결과를 검증한다."""
    return validate_stock_tool_results(state)
