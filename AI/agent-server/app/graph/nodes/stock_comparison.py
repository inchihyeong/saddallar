"""두 종목 비교와 비슷한 종목 조회의 종목 식별, Tool 호출, 결과 검증.

한 종목 분석(stock_identification·stock_guardrail)과 같은 원칙을 여러 종목에 적용한다.
- 종목은 search_stock 결과와 정확히 일치할 때만 확정한다. 코드만 받아도 검색해 이름을 채운다.
- Tool 호출은 코드가 만들고, 결과는 호출한 종목·인자와 일치하는 것만 쓴다.
- 비슷한 종목은 조회할 MCP Tool이 없어 모델이 종목명만 제안한다. 검색으로 확정되고
  시세 조회로 기준 종목과 업종이 같다고 확인된 것만 보여주므로, 모델이 지어낸 종목이나
  수치가 답변에 섞이지 않는다.

흐름은 State만 보고 다음 단계를 정한다. 비슷한 종목은 기준 종목 검색 → 후보 제안 →
후보 검색 → 기준·후보 시세 조회 순서로, 검색 노드와 조회 노드를 두 번씩 지난다.
"""

import json
import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol, cast

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, ConfigDict, Field

from app.clients.llm import get_llm
from app.graph.nodes.stock_guardrail import (
    INVALID_IDENTITY_MESSAGE,
    StockIdentityGuardrailError,
    expected_stock_analysis_tools,
    expected_tool_args,
    latest_tool_plan,
    missing_tool_result_error,
    parse_stock_tool_message,
)
from app.graph.nodes.stock_search import (
    SearchResolution,
    build_search_stock_call,
    resolve_search_candidates,
)
from app.graph.state import (
    GraphState,
    ResolvedStock,
    StockAnalysisAspect,
    StockAnalysisIntent,
    StockAnalysisToolName,
    StockComparisonEntry,
    StockComparisonTarget,
    StockInvestmentOpinionResult,
    StockPriceHistoryResult,
    StockQuoteResult,
    StockToolError,
)
from app.prompts.stock_analysis import STOCK_PEER_CANDIDATES_PROMPT

# 후보가 많을수록 search_stock·get_stock_quote 호출이 함께 늘어 KIS 초당 한도에 걸린다.
MAX_PEER_CANDIDATES = 5
MAX_PEER_NAME_LENGTH = 40
# 항목을 말하지 않은 비교 요청은 한 종목 "전반적 분석"과 같은 범위로 본다.
COMPARE_DEFAULT_ASPECTS: tuple[StockAnalysisAspect, ...] = ("QUOTE_BASIC", "TREND", "OPINION")
# 업종 확인과 기본 지표 표시에는 시세·기본정보 하나면 된다.
SIMILAR_TOOLS: tuple[StockAnalysisToolName, ...] = ("get_stock_quote",)


class StockPeerCandidatesError(ValueError):
    """비슷한 종목 후보 생성 입력 또는 구조화 출력 계약 오류."""


class StockPeerCandidates(BaseModel):
    """모델이 제안한 비슷한 종목 후보. 검색·업종 확인 전에는 사용자에게 보이지 않는다."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    names: list[str] = Field(
        default_factory=list,
        description="기준 종목과 사업이 비슷한 국내 상장 보통주의 정확한 종목명. 최대 다섯 개",
    )


class PeerCandidatesModel(Protocol):
    async def ainvoke(self, messages: Any) -> Any: ...


# --- Intent → 식별 대상 --------------------------------------------------------


def is_comparison_mode(state: GraphState) -> bool:
    """두 종목 비교나 비슷한 종목 요청인지 판정한다."""
    intent = state.get("stock_analysis_intent")
    return intent is not None and intent.mode != "SINGLE"


def comparison_targets(intent: StockAnalysisIntent) -> tuple[StockComparisonTarget, ...]:
    """사용자가 말한 종목을 말한 순서대로 검색 대상으로 만든다."""
    identifiers = [(intent.stock, intent.symbol)]
    if intent.mode == "COMPARE":
        identifiers.append((intent.compare_stock, intent.compare_symbol))
    return tuple(
        StockComparisonTarget(origin="USER", stock=stock, symbol=symbol)
        for stock, symbol in identifiers
        if stock is not None or symbol is not None
    )


def cleared_comparison_state(
    targets: tuple[StockComparisonTarget, ...] = (),
) -> GraphState:
    """체크포인터에 남은 이전 턴의 비교 대상과 결과가 새 요청에 섞이지 않게 한다."""
    return {
        "stock_comparison_targets": targets,
        "stock_comparison_entries": (),
        "stock_peer_candidate_names": None,
    }


# --- 종목 식별 ----------------------------------------------------------------


def validated_target_symbol(target: StockComparisonTarget) -> str:
    """search_stock 결과로 출처가 입증된 종목코드만 반환한다."""
    resolved = target.resolved
    if (
        target.status != "RESOLVED"
        or resolved is None
        or resolved.source != "SEARCH_RESULT"
    ):
        raise StockIdentityGuardrailError(INVALID_IDENTITY_MESSAGE)
    matched = [
        candidate
        for candidate in target.candidates
        if candidate.symbol == resolved.symbol
        and candidate.name == resolved.name
        and candidate.market == resolved.market
    ]
    if (
        len(matched) != 1
        or (target.stock is not None and target.stock != resolved.name)
        or (target.symbol is not None and target.symbol != resolved.symbol)
    ):
        raise StockIdentityGuardrailError(INVALID_IDENTITY_MESSAGE)
    return resolved.symbol


def _is_validated(target: StockComparisonTarget) -> bool:
    try:
        validated_target_symbol(target)
    except StockIdentityGuardrailError:
        return False
    return True


def _targets(state: GraphState) -> tuple[StockComparisonTarget, ...]:
    return state.get("stock_comparison_targets", ())


def user_targets(state: GraphState) -> tuple[StockComparisonTarget, ...]:
    return tuple(target for target in _targets(state) if target.origin == "USER")


def peer_targets(state: GraphState) -> tuple[StockComparisonTarget, ...]:
    return tuple(target for target in _targets(state) if target.origin == "PEER")


def unresolved_user_targets(state: GraphState) -> tuple[StockComparisonTarget, ...]:
    """사용자에게 다시 물어야 하는 종목. 모델이 제안한 후보는 되묻지 않는다."""
    return tuple(target for target in user_targets(state) if target.status != "RESOLVED")


def duplicate_user_target(state: GraphState) -> ResolvedStock | None:
    """두 종목이 같은 종목으로 확정됐다면 그 종목을 반환한다."""
    seen: set[str] = set()
    for target in user_targets(state):
        if target.resolved is None:
            continue
        if target.resolved.symbol in seen:
            return target.resolved
        seen.add(target.resolved.symbol)
    return None


def needs_comparison_search(state: GraphState) -> bool:
    return any(target.status == "SEARCH_REQUIRED" for target in _targets(state))


def _search_query(target: StockComparisonTarget) -> str:
    # 종목명이 있으면 이름으로, 코드만 있으면 코드로 검색한다.
    query = target.stock or target.symbol
    if query is None:  # StockComparisonTarget 검증이 막지만 타입을 좁힌다.
        raise ValueError("종목 검색에는 종목명이나 종목코드가 필요합니다.")
    return query


async def stock_comparison_search_tool_call_node(state: GraphState) -> GraphState:
    """검색이 필요한 종목마다 search_stock 호출을 만들어 한 메시지로 병렬 실행되게 한다."""
    calls: list[dict[str, Any]] = []
    targets: list[StockComparisonTarget] = []
    for target in _targets(state):
        if target.status == "SEARCH_REQUIRED":
            call = build_search_stock_call(_search_query(target))
            calls.append(call)
            target = target.model_copy(update={"search_call_id": call["id"]})
        targets.append(target)
    if not calls:
        raise ValueError("종목 검색 Tool 호출에는 검색이 필요한 종목이 있어야 합니다.")
    return {
        "messages": [AIMessage(content="", tool_calls=calls)],
        "stock_comparison_targets": tuple(targets),
    }


def _plan_results(state: GraphState) -> tuple[AIMessage | None, list[ToolMessage]]:
    latest = latest_tool_plan(state)
    if latest is None:
        return None, []
    index, plan = latest
    messages = state.get("messages", [])[index + 1 :]
    return plan, [message for message in messages if isinstance(message, ToolMessage)]


def _usable_targets(
    targets: tuple[StockComparisonTarget, ...],
) -> tuple[StockComparisonTarget, ...]:
    """사용자 종목은 그대로 두고, 확정되지 않았거나 중복된 후보는 버린다."""
    seen = {
        target.resolved.symbol
        for target in targets
        if target.origin == "USER" and target.resolved is not None
    }
    kept: list[StockComparisonTarget] = []
    peer_count = 0
    for target in targets:
        if target.origin == "USER":
            kept.append(target)
            continue
        if (
            not _is_validated(target)
            or target.resolved is None
            or target.resolved.symbol in seen
            or peer_count >= MAX_PEER_CANDIDATES
        ):
            continue
        seen.add(target.resolved.symbol)
        peer_count += 1
        kept.append(target)
    return tuple(kept)


def resolve_comparison_search_results(state: GraphState) -> GraphState:
    """search_stock 응답을 호출 ID로 종목에 연결하고 정확히 일치한 종목만 확정한다."""
    plan, responses = _plan_results(state)
    planned_ids = {call["id"] for call in plan.tool_calls} if plan is not None else set()
    targets: list[StockComparisonTarget] = []
    for target in _targets(state):
        if target.status != "SEARCH_REQUIRED":
            targets.append(target)
            continue
        matches = [
            message
            for message in responses
            if target.search_call_id is not None
            and message.tool_call_id == target.search_call_id
        ]
        if target.search_call_id not in planned_ids or len(matches) != 1:
            resolution = SearchResolution("INVALID_RESULT")
        else:
            resolution = resolve_search_candidates(
                matches[0],
                stock=target.stock,
                symbol=target.symbol,
            )
        targets.append(
            target.model_copy(
                update={
                    "status": resolution.status,
                    "candidates": resolution.candidates,
                    "resolved": resolution.resolved,
                    "error": resolution.error,
                }
            )
        )

    update: GraphState = {"stock_comparison_targets": _usable_targets(tuple(targets))}
    if any(
        target.origin == "USER" and target.status == "RESOLVED" and not _is_validated(target)
        for target in targets
    ):
        update["stock_analysis_error"] = "INVALID_IDENTITY"
    return update


async def stock_comparison_search_result_node(state: GraphState) -> GraphState:
    """LangGraph 노드 형태로 종목 검색 결과를 비교 대상에 반영한다."""
    return resolve_comparison_search_results(state)


# --- 비슷한 종목 후보 ----------------------------------------------------------


def needs_peer_candidates(state: GraphState) -> bool:
    intent = state.get("stock_analysis_intent")
    return (
        intent is not None
        and intent.mode == "SIMILAR"
        and state.get("stock_peer_candidate_names") is None
    )


def build_peer_candidates_input(state: GraphState) -> str:
    """검색으로 확정된 기준 종목의 이름과 시장만 모델에 넘긴다."""
    targets = user_targets(state)
    if len(targets) != 1:
        raise StockPeerCandidatesError("비슷한 종목 후보 생성에는 기준 종목 하나가 필요합니다.")
    try:
        validated_target_symbol(targets[0])
    except StockIdentityGuardrailError as exc:
        raise StockPeerCandidatesError(
            "비슷한 종목 후보 생성에는 출처가 확인된 기준 종목이 필요합니다."
        ) from exc
    resolved = targets[0].resolved
    assert resolved is not None
    payload = {"base": {"name": resolved.name, "market": resolved.market}}
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def normalized_peer_names(names: Sequence[str], *, base: ResolvedStock) -> tuple[str, ...]:
    """빈 값·중복·기준 종목을 빼고 최대 개수까지만 남긴다. 이름 보정은 하지 않는다."""
    unique: list[str] = []
    for raw in names:
        name = raw.strip()
        if (
            not name
            or len(name) > MAX_PEER_NAME_LENGTH
            or name in {base.name, base.symbol}
            or name in unique
        ):
            continue
        unique.append(name)
    return tuple(unique[:MAX_PEER_CANDIDATES])


async def stock_peer_candidates_node(
    state: GraphState,
    *,
    model: PeerCandidatesModel | None = None,
) -> GraphState:
    """기준 종목과 사업이 비슷한 종목명을 모델에서 받아 검색 대상으로 추가한다."""
    prompt_input = build_peer_candidates_input(state)
    messages = [
        SystemMessage(content=STOCK_PEER_CANDIDATES_PROMPT),
        HumanMessage(content=prompt_input),
    ]
    try:
        resolved_model = model
        if resolved_model is None:
            resolved_model = cast(
                PeerCandidatesModel,
                get_llm().with_structured_output(StockPeerCandidates),
            )
        response = await resolved_model.ainvoke(messages)
        if not isinstance(response, StockPeerCandidates):
            response = StockPeerCandidates.model_validate(response)
    except Exception as exc:
        raise StockPeerCandidatesError("비슷한 종목 후보 생성에 실패했습니다.") from exc

    base = user_targets(state)[0].resolved
    assert base is not None
    names = normalized_peer_names(response.names, base=base)
    peers = tuple(StockComparisonTarget(origin="PEER", stock=name) for name in names)
    return {
        "stock_peer_candidate_names": names,
        "stock_comparison_targets": (*_targets(state), *peers),
    }


def create_stock_peer_candidates_node(
    model: PeerCandidatesModel,
) -> Callable[[GraphState], Awaitable[GraphState]]:
    """테스트와 그래프 조립에서 후보 모델 의존성을 고정한다."""

    async def node(state: GraphState) -> GraphState:
        return await stock_peer_candidates_node(state, model=model)

    return node


# --- 시세·추세·투자의견 조회 ----------------------------------------------------


def comparison_tools(intent: StockAnalysisIntent) -> tuple[StockAnalysisToolName, ...]:
    """비교는 요청 항목대로, 비슷한 종목은 시세·기본정보만 조회한다."""
    if intent.mode == "SIMILAR":
        return SIMILAR_TOOLS
    return expected_stock_analysis_tools(intent)


def pending_data_targets(
    state: GraphState,
) -> tuple[tuple[StockComparisonTarget, str], ...]:
    """출처가 입증됐고 아직 조회 결과가 없는 종목과 그 코드."""
    done = {entry.stock.symbol for entry in state.get("stock_comparison_entries", ())}
    pending: list[tuple[StockComparisonTarget, str]] = []
    for target in _targets(state):
        try:
            symbol = validated_target_symbol(target)
        except StockIdentityGuardrailError:
            continue
        if symbol not in done:
            pending.append((target, symbol))
    return tuple(pending)


def _call_key(name: Any, args: Any) -> str:
    return json.dumps({"name": name, "args": args}, ensure_ascii=False, sort_keys=True)


def _expected_calls(state: GraphState) -> list[tuple[StockAnalysisToolName, dict[str, Any]]]:
    intent = state.get("stock_analysis_intent")
    if intent is None:
        return []
    return [
        (tool, expected_tool_args(tool, symbol=symbol, intent=intent))
        for _, symbol in pending_data_targets(state)
        for tool in comparison_tools(intent)
    ]


async def stock_comparison_tool_call_node(
    state: GraphState,
) -> dict[str, list[AIMessage]]:
    """확정된 모든 종목의 조회 Tool 호출을 한 메시지에 담아 병렬 실행되게 한다."""
    expected = _expected_calls(state)
    if not expected:
        raise ValueError("비교 조회 Tool 호출에는 확정된 종목과 조회 항목이 필요합니다.")
    calls = [
        {
            "name": tool,
            "args": args,
            "id": f"call_{uuid.uuid4().hex}",
            "type": "tool_call",
        }
        for tool, args in expected
    ]
    return {"messages": [AIMessage(content="", tool_calls=calls)]}


def validate_comparison_results(state: GraphState) -> GraphState:
    """최신 조회 호출이 계약과 같은지 확인하고 종목별 검증된 결과만 남긴다."""
    intent = state.get("stock_analysis_intent")
    expected = _expected_calls(state)
    plan, results = _plan_results(state)
    if intent is None or not expected or plan is None:
        return {"stock_analysis_error": "INVALID_TOOL_PLAN"}

    call_ids = [call.get("id") for call in plan.tool_calls]
    expected_keys = sorted(_call_key(tool, args) for tool, args in expected)
    planned_keys = sorted(_call_key(call.get("name"), call.get("args")) for call in plan.tool_calls)
    if (
        planned_keys != expected_keys
        or any(not isinstance(call_id, str) or not call_id for call_id in call_ids)
        or len(set(call_ids)) != len(call_ids)
        or any(message.tool_call_id not in call_ids for message in results)
    ):
        return {"stock_analysis_error": "INVALID_TOOL_PLAN"}

    calls_by_key = {_call_key(call["name"], call["args"]): call for call in plan.tool_calls}
    entries = list(state.get("stock_comparison_entries", ()))
    for target, symbol in pending_data_targets(state):
        quote: StockQuoteResult | None = None
        history: StockPriceHistoryResult | None = None
        opinion: StockInvestmentOpinionResult | None = None
        errors: list[StockToolError] = []
        for tool in comparison_tools(intent):
            args = expected_tool_args(tool, symbol=symbol, intent=intent)
            call = calls_by_key[_call_key(tool, args)]
            matching = [
                message
                for message in results
                if message.tool_call_id == call["id"] and message.name == tool
            ]
            if len(matching) != 1:
                errors.append(missing_tool_result_error(tool))
                continue
            result = parse_stock_tool_message(tool, matching[0], symbol=symbol, args=args)
            if isinstance(result, StockToolError):
                errors.append(result)
            elif isinstance(result, StockQuoteResult):
                quote = result
            elif isinstance(result, StockPriceHistoryResult):
                history = result
            else:
                opinion = result

        assert target.resolved is not None  # validated_target_symbol이 보장한다.
        entries.append(
            StockComparisonEntry(
                origin=target.origin,
                stock=target.resolved,
                quote=quote,
                history=history,
                opinion=opinion,
                errors=tuple(errors),
            )
        )
    return {"stock_comparison_entries": tuple(entries)}


async def stock_comparison_result_guardrail_node(state: GraphState) -> GraphState:
    """LangGraph 노드 형태로 비교 조회 Tool 결과를 검증한다."""
    return validate_comparison_results(state)
