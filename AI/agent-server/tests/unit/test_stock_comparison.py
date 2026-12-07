"""두 종목 비교·비슷한 종목의 Intent 정규화, 식별, 후보 생성, 결과 검증 테스트."""

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from app.graph.nodes.stock_comparison import (
    COMPARE_DEFAULT_ASPECTS,
    MAX_PEER_CANDIDATES,
    StockPeerCandidates,
    StockPeerCandidatesError,
    build_peer_candidates_input,
    comparison_targets,
    duplicate_user_target,
    normalized_peer_names,
    pending_data_targets,
    resolve_comparison_search_results,
    stock_comparison_search_tool_call_node,
    stock_comparison_tool_call_node,
    stock_peer_candidates_node,
    unresolved_user_targets,
    validate_comparison_results,
    validated_target_symbol,
)
from app.graph.nodes.stock_error import guard_stock_peers
from app.graph.nodes.stock_guardrail import StockIdentityGuardrailError
from app.graph.nodes.stock_identification import (
    missing_stock_analysis_slots,
    normalized_stock_analysis_intent,
    stock_analysis_intent_node,
)
from app.graph.nodes.stock_search import resolve_search_candidates
from app.graph.state import (
    GraphState,
    ResolvedStock,
    StockAnalysisIntent,
    StockComparisonTarget,
    StockSearchCandidate,
)

SAMSUNG = {"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}
HYNIX = {"symbol": "000660", "name": "SK하이닉스", "market": "KOSPI"}
LG_ELEC = {"symbol": "066570", "name": "LG전자", "market": "KOSPI"}


class FakeModel:
    def __init__(self, response: Any = None, *, error: Exception | None = None):
        self.response = response
        self.error = error
        self.calls: list[list[Any]] = []

    async def ainvoke(self, messages: list[Any]) -> Any:
        self.calls.append(messages)
        if self.error is not None:
            raise self.error
        return self.response


def compare_intent(**overrides: Any) -> StockAnalysisIntent:
    values: dict[str, Any] = {
        "origin_utterance": "삼성전자랑 SK하이닉스 비교해줘",
        "mode": "COMPARE",
        "stock": "삼성전자",
        "compare_stock": "SK하이닉스",
        "aspects": ("QUOTE_BASIC",),
    }
    values.update(overrides)
    return StockAnalysisIntent.model_validate(values)


def similar_intent(**overrides: Any) -> StockAnalysisIntent:
    values: dict[str, Any] = {
        "origin_utterance": "삼성전자랑 비슷한 종목 알려줘",
        "mode": "SIMILAR",
        "stock": "삼성전자",
    }
    values.update(overrides)
    return StockAnalysisIntent.model_validate(values)


def search_message(call_id: str, results: list[dict[str, Any]]) -> ToolMessage:
    return ToolMessage(
        content=json.dumps({"ok": True, "data": {"results": results}}, ensure_ascii=False),
        tool_call_id=call_id,
        name="search_stock",
    )


def resolved_target(
    raw: dict[str, str],
    *,
    origin: str = "USER",
    stock: str | None = None,
    symbol: str | None = None,
) -> StockComparisonTarget:
    candidate = StockSearchCandidate.model_validate(raw)
    return StockComparisonTarget(
        origin=origin,  # type: ignore[arg-type]
        stock=stock if stock is not None or symbol is not None else candidate.name,
        symbol=symbol,
        status="RESOLVED",
        search_call_id=f"call-{candidate.symbol}",
        candidates=(candidate,),
        resolved=ResolvedStock(
            symbol=candidate.symbol,
            name=candidate.name,
            market=candidate.market,
            source="SEARCH_RESULT",
        ),
    )


def quote_payload(symbol: str, name: str, *, sector: str = "전기·전자") -> dict[str, Any]:
    return {
        "ok": True,
        "data": {
            "symbol": symbol,
            "name": name,
            "market": "KOSPI",
            "sector": sector,
            "price": 75000,
            "change": 1000,
            "changeRate": 1.35,
            "open": 74200,
            "high": 75500,
            "low": 74000,
            "prevClose": 74000,
            "volume": 12345678,
            "tickSize": 100,
            "upperLimit": 96200,
            "lowerLimit": 51800,
            "per": 15.2,
            "pbr": 1.4,
            "eps": 4934,
            "bps": 53571,
            "high52w": 80000,
            "low52w": 52000,
            "marketCap": 4470000,
            "sharesOutstanding": 5969782550,
            "isHalted": False,
            "isAdminIssue": False,
            "asOf": "2026-09-16T10:00:00+09:00",
        },
    }


# --- Intent -----------------------------------------------------------------


def test_compare_without_aspects_defaults_to_overall_comparison() -> None:
    intent = normalized_stock_analysis_intent(compare_intent(aspects=()))

    assert intent.aspects == COMPARE_DEFAULT_ASPECTS
    assert missing_stock_analysis_slots(intent) == ()


def test_non_compare_modes_drop_compare_fields() -> None:
    intent = normalized_stock_analysis_intent(
        similar_intent(
            compare_stock="SK하이닉스",
            too_many_targets=True,
            aspects=("TREND",),
        )
    )

    assert intent.compare_stock is None
    assert intent.too_many_targets is False
    assert intent.aspects == ()
    assert missing_stock_analysis_slots(intent) == ()


@pytest.mark.parametrize(
    ("stock_intent", "expected"),
    [
        (compare_intent(compare_stock=None), ("compare_target",)),
        (compare_intent(stock=None, compare_stock=None), ("target", "compare_target")),
        (compare_intent(compare_stock=None, too_many_targets=True), ()),
        (similar_intent(stock=None), ("target",)),
    ],
)
def test_comparison_missing_slots(
    stock_intent: StockAnalysisIntent,
    expected: tuple[str, ...],
) -> None:
    assert missing_stock_analysis_slots(stock_intent) == expected


async def test_intent_node_builds_user_targets_in_spoken_order() -> None:
    model = FakeModel(compare_intent(compare_stock=None, compare_symbol="000660"))

    update = await stock_analysis_intent_node(
        {"messages": [HumanMessage(content="삼성전자랑 000660 비교해줘")]},
        model=model,
    )

    targets = update["stock_comparison_targets"]
    assert [(target.stock, target.symbol) for target in targets] == [
        ("삼성전자", None),
        (None, "000660"),
    ]
    assert all(target.status == "SEARCH_REQUIRED" for target in targets)
    # 한 종목용 식별 키는 쓰지 않는다.
    assert update["stock_identification_status"] == "UNRESOLVED"
    assert update["resolved_stock"] is None
    assert update["stock_peer_candidate_names"] is None
    assert update["stock_comparison_entries"] == ()


async def test_intent_node_skips_targets_when_compare_target_missing() -> None:
    model = FakeModel(compare_intent(compare_stock=None))

    update = await stock_analysis_intent_node(
        {"messages": [HumanMessage(content="삼성전자랑 비교해줘")]},
        model=model,
    )

    assert update["stock_analysis_missing_slots"] == ("compare_target",)
    assert update["stock_comparison_targets"] == ()


async def test_single_mode_intent_clears_previous_comparison_state() -> None:
    model = FakeModel(
        StockAnalysisIntent(
            origin_utterance="삼성전자 현재가",
            stock="삼성전자",
            aspects=("QUOTE_PRICE",),
        )
    )

    update = await stock_analysis_intent_node(
        {
            "messages": [HumanMessage(content="삼성전자 현재가")],
            "stock_comparison_targets": (resolved_target(SAMSUNG),),
            "stock_peer_candidate_names": ("SK하이닉스",),
        },
        model=model,
    )

    assert update["stock_comparison_targets"] == ()
    assert update["stock_peer_candidate_names"] is None
    assert update["stock_identification_status"] == "SEARCH_REQUIRED"


def test_comparison_targets_ignore_compare_fields_for_similar() -> None:
    targets = comparison_targets(similar_intent())

    assert len(targets) == 1
    assert targets[0].origin == "USER"
    assert targets[0].stock == "삼성전자"


# --- 식별 -------------------------------------------------------------------


def test_symbol_only_search_resolves_exact_symbol_with_name() -> None:
    resolution = resolve_search_candidates(
        search_message("call-1", [SAMSUNG, HYNIX]),
        stock=None,
        symbol="000660",
    )

    assert resolution.status == "RESOLVED"
    assert resolution.resolved is not None
    assert resolution.resolved.name == "SK하이닉스"
    assert resolution.resolved.source == "SEARCH_RESULT"


def test_symbol_only_search_without_exact_symbol_is_not_found() -> None:
    resolution = resolve_search_candidates(
        search_message("call-1", [SAMSUNG]),
        stock=None,
        symbol="000660",
    )

    assert resolution.status == "NOT_FOUND"
    assert resolution.resolved is None


async def test_search_tool_call_searches_every_pending_target_at_once() -> None:
    state: GraphState = {
        "stock_comparison_targets": comparison_targets(
            compare_intent(compare_stock=None, compare_symbol="000660")
        )
    }

    update = await stock_comparison_search_tool_call_node(state)

    calls = update["messages"][0].tool_calls
    assert [call["args"]["query"] for call in calls] == ["삼성전자", "000660"]
    assert [target.search_call_id for target in update["stock_comparison_targets"]] == [
        call["id"] for call in calls
    ]


def _searched_state(
    targets: tuple[StockComparisonTarget, ...],
    responses: dict[str, list[dict[str, Any]]],
) -> GraphState:
    """각 대상의 search_call_id로 호출·응답 메시지를 만든다."""
    pending = [target for target in targets if target.status == "SEARCH_REQUIRED"]
    plan = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "search_stock",
                "args": {"query": target.stock or target.symbol, "limit": 5},
                "id": target.search_call_id,
                "type": "tool_call",
            }
            for target in pending
        ],
    )
    messages: list[Any] = [plan]
    messages.extend(
        search_message(call_id, results) for call_id, results in responses.items()
    )
    return {"stock_comparison_targets": targets, "messages": messages}


def _pending(stock: str | None = None, *, symbol: str | None = None, origin: str = "USER"):
    call_id = f"call-{stock or symbol}"
    return StockComparisonTarget(
        origin=origin,  # type: ignore[arg-type]
        stock=stock,
        symbol=symbol,
        search_call_id=call_id,
    )


def test_search_results_resolve_each_target_by_call_id() -> None:
    state = _searched_state(
        (_pending("삼성전자"), _pending(symbol="000660")),
        {
            "call-000660": [HYNIX],
            "call-삼성전자": [SAMSUNG, {**SAMSUNG, "symbol": "005935", "name": "삼성전자우"}],
        },
    )

    update = resolve_comparison_search_results(state)

    targets = update["stock_comparison_targets"]
    assert [target.status for target in targets] == ["RESOLVED", "RESOLVED"]
    assert [validated_target_symbol(target) for target in targets] == ["005930", "000660"]
    assert "stock_analysis_error" not in update


def test_ambiguous_user_target_is_kept_for_asking_back() -> None:
    state = _searched_state(
        (_pending("삼성"), _pending("SK하이닉스")),
        {"call-삼성": [SAMSUNG, LG_ELEC], "call-SK하이닉스": [HYNIX]},
    )

    update = resolve_comparison_search_results(state)
    unresolved = unresolved_user_targets(update)

    assert [target.stock for target in unresolved] == ["삼성"]
    assert unresolved[0].status == "AMBIGUOUS"
    assert len(unresolved[0].candidates) == 2


def test_search_result_with_unknown_call_id_is_invalid() -> None:
    target = _pending("삼성전자")
    state = _searched_state((target,), {"call-other": [SAMSUNG]})

    update = resolve_comparison_search_results(state)

    assert update["stock_comparison_targets"][0].status == "INVALID_RESULT"


def test_unresolved_and_duplicate_peers_are_dropped() -> None:
    base = resolved_target(SAMSUNG)
    peer_names = ["SK하이닉스", "삼성전자", "없는전자", "LG전자", "LG전자2"]
    peers = tuple(_pending(name, origin="PEER") for name in peer_names)
    state = _searched_state(
        (base, *peers),
        {
            "call-SK하이닉스": [HYNIX],
            # 모델이 기준 종목을 다시 제안해도 버린다.
            "call-삼성전자": [SAMSUNG],
            "call-없는전자": [],
            "call-LG전자": [LG_ELEC],
            # 다른 이름으로 같은 종목이 확정되면 중복이다.
            "call-LG전자2": [{**LG_ELEC, "name": "LG전자2"}],
        },
    )

    update = resolve_comparison_search_results(state)

    targets = update["stock_comparison_targets"]
    assert [target.resolved.symbol for target in targets if target.resolved] == [
        "005930",
        "000660",
        "066570",
    ]
    assert [target.origin for target in targets] == ["USER", "PEER", "PEER"]


def test_validated_target_symbol_rejects_resolution_not_in_candidates() -> None:
    target = resolved_target(SAMSUNG).model_copy(
        update={
            "resolved": ResolvedStock(
                symbol="000660",
                name="삼성전자",
                market="KOSPI",
                source="SEARCH_RESULT",
            )
        }
    )

    with pytest.raises(StockIdentityGuardrailError):
        validated_target_symbol(target)


def test_duplicate_user_targets_are_detected() -> None:
    state: GraphState = {
        "stock_comparison_targets": (
            resolved_target(SAMSUNG),
            resolved_target(SAMSUNG, stock=None, symbol="005930"),
        )
    }

    duplicate = duplicate_user_target(state)

    assert duplicate is not None
    assert duplicate.symbol == "005930"


# --- 비슷한 종목 후보 --------------------------------------------------------


def test_peer_names_are_normalized_without_guessing() -> None:
    base = ResolvedStock(symbol="005930", name="삼성전자", market="KOSPI", source="SEARCH_RESULT")

    names = normalized_peer_names(
        [" SK하이닉스 ", "", "삼성전자", "005930", "SK하이닉스", "가" * 41]
        + ["A", "B", "C", "D", "E"],
        base=base,
    )

    assert names == ("SK하이닉스", "A", "B", "C", "D")
    assert len(names) == MAX_PEER_CANDIDATES


async def test_peer_candidates_node_sends_only_verified_base_and_adds_peer_targets() -> None:
    model = FakeModel(StockPeerCandidates(names=["SK하이닉스", "LG전자"]))
    state: GraphState = {
        "stock_analysis_intent": similar_intent(),
        "stock_comparison_targets": (resolved_target(SAMSUNG),),
    }

    update = await stock_peer_candidates_node(state, model=model)

    system, human = model.calls[0]
    assert isinstance(system, SystemMessage)
    assert json.loads(human.content) == {"base": {"name": "삼성전자", "market": "KOSPI"}}
    assert update["stock_peer_candidate_names"] == ("SK하이닉스", "LG전자")
    peers = update["stock_comparison_targets"][1:]
    assert [(peer.origin, peer.stock, peer.status) for peer in peers] == [
        ("PEER", "SK하이닉스", "SEARCH_REQUIRED"),
        ("PEER", "LG전자", "SEARCH_REQUIRED"),
    ]


def test_peer_candidates_require_verified_base() -> None:
    state: GraphState = {"stock_comparison_targets": (_pending("삼성전자"),)}

    with pytest.raises(StockPeerCandidatesError):
        build_peer_candidates_input(state)


async def test_peer_candidate_failure_becomes_peer_failed_state() -> None:
    model = FakeModel(error=RuntimeError("gms down"))
    state: GraphState = {
        "stock_analysis_intent": similar_intent(),
        "stock_comparison_targets": (resolved_target(SAMSUNG),),
    }

    async def node(state: GraphState) -> GraphState:
        return await stock_peer_candidates_node(state, model=model)

    update = await guard_stock_peers(node)(state)

    assert update == {"stock_analysis_error": "PEER_FAILED", "stock_peer_candidate_names": ()}


# --- 조회 호출과 결과 검증 ----------------------------------------------------


def _data_state(intent: StockAnalysisIntent, *targets: StockComparisonTarget) -> GraphState:
    return {"stock_analysis_intent": intent, "stock_comparison_targets": targets, "messages": []}


async def test_compare_tool_calls_follow_requested_aspects_for_both_stocks() -> None:
    state = _data_state(
        normalized_stock_analysis_intent(compare_intent(aspects=(), period="3M")),
        resolved_target(SAMSUNG),
        resolved_target(HYNIX),
    )

    update = await stock_comparison_tool_call_node(state)

    calls = [(call["name"], call["args"]) for call in update["messages"][0].tool_calls]
    assert calls == [
        ("get_stock_quote", {"symbol": "005930"}),
        ("get_price_history", {"symbol": "005930", "period": "3M"}),
        ("get_investment_opinion", {"symbol": "005930", "days": 90, "limit": 10}),
        ("get_stock_quote", {"symbol": "000660"}),
        ("get_price_history", {"symbol": "000660", "period": "3M"}),
        ("get_investment_opinion", {"symbol": "000660", "days": 90, "limit": 10}),
    ]


async def test_similar_mode_only_queries_quotes() -> None:
    state = _data_state(
        normalized_stock_analysis_intent(similar_intent()),
        resolved_target(SAMSUNG),
        resolved_target(HYNIX, origin="PEER"),
    )

    update = await stock_comparison_tool_call_node(state)

    assert [
        (call["name"], call["args"]) for call in update["messages"][0].tool_calls
    ] == [
        ("get_stock_quote", {"symbol": "005930"}),
        ("get_stock_quote", {"symbol": "000660"}),
    ]


async def _answered_state(
    state: GraphState,
    responses: dict[str, dict[str, Any]],
) -> GraphState:
    """호출 메시지를 만들고 종목코드별 응답을 붙인다."""
    update = await stock_comparison_tool_call_node(state)
    plan = update["messages"][0]
    messages: list[Any] = [plan]
    for call in plan.tool_calls:
        payload = responses[call["args"]["symbol"]]
        messages.append(
            ToolMessage(
                content=json.dumps(payload, ensure_ascii=False),
                tool_call_id=call["id"],
                name=call["name"],
            )
        )
    return {**state, "messages": messages}


async def test_results_are_stored_per_stock_and_errors_kept_per_stock() -> None:
    state = await _answered_state(
        _data_state(
            normalized_stock_analysis_intent(similar_intent()),
            resolved_target(SAMSUNG),
            resolved_target(HYNIX, origin="PEER"),
        ),
        {
            "005930": quote_payload("005930", "삼성전자"),
            "000660": {
                "ok": False,
                "error": {"code": "RATE_LIMITED", "message": "잠시 후 다시", "retryable": True},
            },
        },
    )

    update = validate_comparison_results(state)

    entries = update["stock_comparison_entries"]
    assert [(entry.origin, entry.stock.symbol) for entry in entries] == [
        ("USER", "005930"),
        ("PEER", "000660"),
    ]
    assert entries[0].quote is not None and entries[0].errors == ()
    assert entries[1].quote is None
    assert entries[1].errors[0].code == "RATE_LIMITED"
    assert pending_data_targets({**state, **update}) == ()


async def test_result_for_other_symbol_is_rejected() -> None:
    state = await _answered_state(
        _data_state(
            normalized_stock_analysis_intent(similar_intent()),
            resolved_target(SAMSUNG),
        ),
        {"005930": quote_payload("000660", "SK하이닉스")},
    )

    update = validate_comparison_results(state)

    entry = update["stock_comparison_entries"][0]
    assert entry.quote is None
    assert entry.errors[0].kind == "INVALID_RESULT"


async def test_plan_with_unexpected_call_is_rejected() -> None:
    state = _data_state(
        normalized_stock_analysis_intent(similar_intent()),
        resolved_target(SAMSUNG),
    )
    state["messages"] = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_stock_quote",
                    "args": {"symbol": "000660"},
                    "id": "call-1",
                    "type": "tool_call",
                }
            ],
        ),
        ToolMessage(
            content=json.dumps(quote_payload("000660", "SK하이닉스")),
            tool_call_id="call-1",
            name="get_stock_quote",
        ),
    ]

    update = validate_comparison_results(state)

    assert update == {"stock_analysis_error": "INVALID_TOOL_PLAN"}
