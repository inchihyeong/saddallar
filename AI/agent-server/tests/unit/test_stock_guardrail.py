"""종목코드 출처와 종목 분석 MCP 결과 Guardrail 테스트."""

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.graph.nodes.stock_analysis_tools import build_stock_analysis_tool_calls
from app.graph.nodes.stock_guardrail import (
    INVALID_IDENTITY_MESSAGE,
    INVALID_TOOL_PLAN_MESSAGE,
    INVALID_TOOL_RESULT_MESSAGE,
    StockIdentityGuardrailError,
    expected_stock_analysis_tools,
    has_validated_stock_identity,
    stock_result_guardrail_node,
    validate_stock_tool_results,
    validated_stock_symbol,
)
from app.graph.state import (
    GraphState,
    ResolvedStock,
    StockAnalysisAspect,
    StockAnalysisIntent,
    StockSearchCandidate,
)

SAMSUNG_CANDIDATE = StockSearchCandidate(
    symbol="005930",
    name="삼성전자",
    market="KOSPI",
)
SAMSUNG_RESOLVED = ResolvedStock(
    symbol="005930",
    name="삼성전자",
    market="KOSPI",
    source="SEARCH_RESULT",
)


def stock_intent(
    aspects: tuple[StockAnalysisAspect, ...] = (
        "QUOTE_BASIC",
        "TREND",
        "OPINION",
    ),
    **overrides: Any,
) -> StockAnalysisIntent:
    values: dict[str, Any] = {
        "origin_utterance": "삼성전자 분석해줘",
        "stock": "삼성전자",
        "aspects": aspects,
        "period": "3M",
    }
    values.update(overrides)
    return StockAnalysisIntent.model_validate(values)


def identified_state(
    aspects: tuple[StockAnalysisAspect, ...] = (
        "QUOTE_BASIC",
        "TREND",
        "OPINION",
    ),
    *,
    intent: StockAnalysisIntent | None = None,
    resolved_stock: ResolvedStock | None = SAMSUNG_RESOLVED,
    candidates: tuple[StockSearchCandidate, ...] = (SAMSUNG_CANDIDATE,),
) -> GraphState:
    return {
        "stock_analysis_intent": intent or stock_intent(aspects),
        "stock_identification_status": "RESOLVED",
        "resolved_stock": resolved_stock,
        "stock_search_candidates": candidates,
    }


def quote_data(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "symbol": "005930",
        "name": "삼성전자",
        "market": "KOSPI",
        "sector": "전기전자",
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
    }
    values.update(overrides)
    return values


def history_data(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "symbol": "005930",
        "name": "삼성전자",
        "period": "3M",
        "from": "2026-06-16",
        "to": "2026-09-16",
        "dataPoints": 14,
        "startPrice": 68000,
        "endPrice": 75000,
        "change": 7000,
        "changeRate": 10.29,
        "high": 78000,
        "highDate": "2026-09-10",
        "low": 65000,
        "lowDate": "2026-06-20",
        "avgVolume": 11000000,
        "volumeTrend": "증가",
        "trend": "상승",
        "volatility": 1.85,
    }
    values.update(overrides)
    return values


def opinion_data(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "symbol": "005930",
        "name": "삼성전자",
        "currentPrice": 75000,
        "opinionCount": 2,
        "returned": 2,
        "consensus": {"매수": 2},
        "opinions": [
            {
                "date": "2026-09-15",
                "brokerage": "한국증권",
                "opinion": "BUY",
                "opinionLabel": "매수",
                "prevOpinion": "중립",
                "targetPrice": 90000,
                "gapRate": 20.0,
            },
            {
                "date": "2026-09-10",
                "brokerage": "미래증권",
                "opinion": "매수",
                "opinionLabel": "매수",
                "prevOpinion": None,
                "targetPrice": 88000,
                "gapRate": 17.33,
            },
        ],
        "asOf": "2026-09-16T10:00:00+09:00",
    }
    values.update(overrides)
    return values


def ok(data: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "data": data}


def tool_message(call: dict[str, Any], payload: dict[str, Any]) -> ToolMessage:
    return ToolMessage(
        content=json.dumps(payload, ensure_ascii=False),
        tool_call_id=call["id"],
        name=call["name"],
    )


def result_state(
    payloads: dict[str, dict[str, Any]],
    *,
    aspects: tuple[StockAnalysisAspect, ...] = (
        "QUOTE_BASIC",
        "TREND",
        "OPINION",
    ),
) -> GraphState:
    state = identified_state(aspects)
    calls = build_stock_analysis_tool_calls(state)
    plan = AIMessage(content="", tool_calls=calls)
    state["messages"] = [
        plan,
        *[
            tool_message(call, payloads[call["name"]])
            for call in calls
            if call["name"] in payloads
        ],
    ]
    return state


def all_valid_payloads() -> dict[str, dict[str, Any]]:
    return {
        "get_stock_quote": ok(quote_data()),
        "get_price_history": ok(history_data()),
        "get_investment_opinion": ok(opinion_data()),
    }


def test_user_symbol_is_valid_only_when_it_matches_explicit_intent() -> None:
    valid = identified_state(
        ("QUOTE_BASIC",),
        intent=stock_intent(
            ("QUOTE_BASIC",),
            stock=None,
            symbol="005930",
            period=None,
        ),
        resolved_stock=ResolvedStock(symbol="005930", source="USER_SYMBOL"),
        candidates=(),
    )
    guessed = identified_state(
        ("QUOTE_BASIC",),
        intent=stock_intent(
            ("QUOTE_BASIC",),
            stock=None,
            symbol="005930",
            period=None,
        ),
        resolved_stock=ResolvedStock(symbol="000660", source="USER_SYMBOL"),
        candidates=(),
    )

    assert validated_stock_symbol(valid) == "005930"
    assert has_validated_stock_identity(valid) is True
    with pytest.raises(StockIdentityGuardrailError, match=INVALID_IDENTITY_MESSAGE):
        validated_stock_symbol(guessed)
    assert has_validated_stock_identity(guessed) is False


def test_search_result_must_exist_in_candidates_and_match_intent() -> None:
    valid = identified_state(("QUOTE_BASIC",))
    missing_candidate = identified_state(("QUOTE_BASIC",), candidates=())
    conflicting_name = identified_state(
        ("QUOTE_BASIC",),
        intent=stock_intent(("QUOTE_BASIC",), stock="SK하이닉스", period=None),
    )

    assert validated_stock_symbol(valid) == "005930"
    for invalid in (missing_candidate, conflicting_name):
        with pytest.raises(StockIdentityGuardrailError):
            validated_stock_symbol(invalid)


def test_expected_tools_follow_intent_aspects_in_canonical_order() -> None:
    intent = stock_intent(("OPINION", "QUOTE_BASIC", "TREND"))

    assert expected_stock_analysis_tools(intent) == (
        "get_stock_quote",
        "get_price_history",
        "get_investment_opinion",
    )

    assert expected_stock_analysis_tools(stock_intent(("QUOTE_PRICE",))) == (
        "get_stock_quote",
    )


def test_all_valid_results_are_stored_as_typed_state() -> None:
    update = validate_stock_tool_results(result_state(all_valid_payloads()))

    assert update["stock_analysis_error"] is None
    assert update["stock_tool_errors"] == ()
    assert update["stock_quote_result"] is not None
    assert update["stock_quote_result"].price == 75000
    assert update["stock_price_history_result"] is not None
    assert update["stock_price_history_result"].trend == "상승"
    assert update["stock_investment_opinion_result"] is not None
    assert update["stock_investment_opinion_result"].opinions[0].brokerage == "한국증권"


def test_empty_history_is_a_valid_result_without_derived_fields() -> None:
    state = result_state(
        {
            "get_price_history": ok(
                {
                    "symbol": "005930",
                    "name": "삼성전자",
                    "period": "3M",
                    "dataPoints": 0,
                }
            )
        },
        aspects=("TREND",),
    )

    update = validate_stock_tool_results(state)

    result = update["stock_price_history_result"]
    assert update["stock_tool_errors"] == ()
    assert result is not None
    assert result.data_points == 0
    assert result.trend is None


def test_one_tool_failure_does_not_discard_other_valid_results() -> None:
    payloads = all_valid_payloads()
    payloads["get_price_history"] = {
        "ok": False,
        "error": {
            "code": "UPSTREAM_TIMEOUT",
            "message": "증권사 응답이 지연되고 있습니다.",
            "retryable": False,
        },
    }

    update = validate_stock_tool_results(result_state(payloads))

    assert update["stock_analysis_error"] is None
    assert update["stock_quote_result"] is not None
    assert update["stock_price_history_result"] is None
    assert update["stock_investment_opinion_result"] is not None
    assert len(update["stock_tool_errors"]) == 1
    error = update["stock_tool_errors"][0]
    assert error.tool == "get_price_history"
    assert error.kind == "TOOL_ERROR"
    assert error.code == "UPSTREAM_TIMEOUT"


def test_missing_tool_result_is_recorded_while_valid_results_survive() -> None:
    payloads = all_valid_payloads()
    del payloads["get_price_history"]

    update = validate_stock_tool_results(result_state(payloads))

    assert update["stock_quote_result"] is not None
    assert update["stock_investment_opinion_result"] is not None
    assert [(error.tool, error.kind) for error in update["stock_tool_errors"]] == [
        ("get_price_history", "MISSING_RESULT")
    ]


@pytest.mark.parametrize(
    ("tool", "payload"),
    [
        ("get_stock_quote", ok(quote_data(price="75000"))),
        ("get_stock_quote", ok(quote_data(symbol="000660"))),
        ("get_price_history", ok(history_data(trend=None))),
        ("get_price_history", ok(history_data(period="1M"))),
        (
            "get_investment_opinion",
            ok(
                opinion_data(
                    opinions=[
                        {
                            **opinion_data()["opinions"][0],
                            "brokerage": "",
                        },
                        opinion_data()["opinions"][1],
                    ]
                )
            ),
        ),
        ("get_investment_opinion", ok(opinion_data(returned=1))),
    ],
    ids=[
        "numeric-string",
        "wrong-symbol",
        "incomplete-history",
        "wrong-period",
        "missing-attribution",
        "wrong-opinion-count",
    ],
)
def test_invalid_tool_data_is_never_stored(
    tool: str,
    payload: dict[str, Any],
) -> None:
    aspect_by_tool: dict[str, tuple[StockAnalysisAspect, ...]] = {
        "get_stock_quote": ("QUOTE_BASIC",),
        "get_price_history": ("TREND",),
        "get_investment_opinion": ("OPINION",),
    }
    update = validate_stock_tool_results(
        result_state({tool: payload}, aspects=aspect_by_tool[tool])
    )

    assert update["stock_quote_result"] is None
    assert update["stock_price_history_result"] is None
    assert update["stock_investment_opinion_result"] is None
    assert update["stock_analysis_narrative"] is None
    assert len(update["stock_tool_errors"]) == 1
    assert update["stock_tool_errors"][0].kind == "INVALID_RESULT"
    assert update["stock_tool_errors"][0].message == INVALID_TOOL_RESULT_MESSAGE


def test_malformed_mcp_error_is_treated_as_invalid_result() -> None:
    state = result_state(
        {"get_stock_quote": {"ok": False, "error": {"message": "실패"}}},
        aspects=("QUOTE_BASIC",),
    )

    update = validate_stock_tool_results(state)

    assert update["stock_tool_errors"][0].kind == "INVALID_RESULT"
    assert update["stock_tool_errors"][0].code is None


def test_tool_plan_with_unverified_symbol_is_rejected_before_results() -> None:
    state = result_state(all_valid_payloads())
    plan = state["messages"][0]
    assert isinstance(plan, AIMessage)
    calls = [dict(call) for call in plan.tool_calls]
    calls[0]["args"] = {"symbol": "000660"}
    state["messages"][0] = AIMessage(content="", tool_calls=calls)

    update = validate_stock_tool_results(state)

    assert update["stock_analysis_error"] == "INVALID_TOOL_PLAN"
    assert update["stock_quote_result"] is None
    assert update["stock_tool_errors"][0].message == INVALID_TOOL_PLAN_MESSAGE


def test_forged_resolved_stock_is_rejected_before_tool_results() -> None:
    state = result_state(all_valid_payloads())
    state["resolved_stock"] = ResolvedStock(symbol="000660", source="USER_SYMBOL")

    update = validate_stock_tool_results(state)

    assert update["stock_analysis_error"] == "INVALID_IDENTITY"
    assert update["stock_tool_errors"][0].message == INVALID_IDENTITY_MESSAGE


def test_unexpected_tool_message_invalidates_latest_batch() -> None:
    state = result_state(all_valid_payloads())
    state["messages"].append(
        ToolMessage(
            content=json.dumps(ok({"results": []})),
            tool_call_id="unexpected-call",
            name="search_stock",
        )
    )

    update = validate_stock_tool_results(state)

    assert update["stock_analysis_error"] == "INVALID_TOOL_PLAN"
    assert update["stock_tool_errors"][0].kind == "UNEXPECTED_TOOL"


def test_guardrail_clears_previous_results_before_processing_failure() -> None:
    initial = validate_stock_tool_results(result_state(all_valid_payloads()))
    state = result_state(
        {"get_stock_quote": {"ok": True, "data": {}}},
        aspects=("QUOTE_BASIC",),
    )
    state.update(initial)

    update = validate_stock_tool_results(state)

    assert update["stock_quote_result"] is None
    assert update["stock_price_history_result"] is None
    assert update["stock_investment_opinion_result"] is None


async def test_result_guardrail_node_delegates_to_validator() -> None:
    update = await stock_result_guardrail_node(result_state(all_valid_payloads()))

    assert update["stock_analysis_error"] is None
    assert update["stock_quote_result"] is not None
    assert update["stock_price_history_result"] is not None
    assert update["stock_investment_opinion_result"] is not None
