"""종목 분석 Intent 추출과 search_stock 기반 종목 식별 테스트."""

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.graph.nodes.stock_identification import (
    STOCK_ANALYSIS_INTENT_PROMPT,
    create_stock_analysis_intent_node,
    missing_stock_analysis_slots,
    resolve_stock_search_result,
    should_search_stock,
    stock_analysis_intent_node,
    stock_search_result_node,
    stock_search_tool_call_node,
)
from app.graph.nodes.stock_search import SEARCH_STOCK_LIMIT
from app.graph.state import GraphState, StockAnalysisIntent


class FakeIntentModel:
    def __init__(self, response: Any):
        self.response = response
        self.calls: list[list[Any]] = []

    async def ainvoke(self, messages: list[Any]) -> Any:
        self.calls.append(messages)
        return self.response


def intent(**overrides: Any) -> StockAnalysisIntent:
    values: dict[str, Any] = {
        "origin_utterance": "삼성전자 분석해줘",
        "stock": "삼성전자",
        "aspects": ("QUOTE_BASIC", "TREND", "OPINION"),
    }
    values.update(overrides)
    return StockAnalysisIntent.model_validate(values)


def tool_result(payload: dict[str, Any], *, name: str = "search_stock") -> ToolMessage:
    return ToolMessage(
        content=json.dumps(payload, ensure_ascii=False),
        tool_call_id="call-search",
        name=name,
    )


def search_state(
    results: list[dict[str, Any]],
    *,
    stock_intent: StockAnalysisIntent | None = None,
) -> GraphState:
    return {
        "stock_analysis_intent": stock_intent or intent(),
        "messages": [tool_result({"ok": True, "data": {"results": results}})],
    }


SAMSUNG = {"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}
SAMSUNG_BIO = {
    "symbol": "207940",
    "name": "삼성바이오로직스",
    "market": "KOSPI",
}


@pytest.mark.parametrize(
    ("stock_intent", "expected"),
    [
        (intent(), ()),
        (intent(stock=None, symbol="005930"), ()),
        (intent(stock=None, symbol=None), ("target",)),
        (intent(aspects=()), ("aspects",)),
        (intent(stock=None, symbol=None, aspects=()), ("target", "aspects")),
    ],
)
def test_missing_slots_match_required_identification_values(
    stock_intent: StockAnalysisIntent,
    expected: tuple[str, ...],
) -> None:
    assert missing_stock_analysis_slots(stock_intent) == expected


def test_intent_prompt_describes_supported_aspects_and_forbids_symbol_guessing() -> None:
    assert "QUOTE_PRICE" in STOCK_ANALYSIS_INTENT_PROMPT
    assert "QUOTE_BASIC" in STOCK_ANALYSIS_INTENT_PROMPT
    assert "TREND" in STOCK_ANALYSIS_INTENT_PROMPT
    assert "OPINION" in STOCK_ANALYSIS_INTENT_PROMPT
    assert "종목코드를 추측하지 마세요" in STOCK_ANALYSIS_INTENT_PROMPT
    assert "가격만 물으면" in STOCK_ANALYSIS_INTENT_PROMPT
    assert "매수를 고민" in STOCK_ANALYSIS_INTENT_PROMPT


async def test_intent_node_pins_origin_and_requests_search_for_stock_name() -> None:
    model = FakeIntentModel(intent(origin_utterance="모델이 바꾼 문장"))
    state: GraphState = {
        "messages": [HumanMessage(content="삼성전자 최근 3개월 분석해줘")],
        "stock_search_candidates": (),
    }

    update = await stock_analysis_intent_node(state, model=model)

    extracted_intent = update["stock_analysis_intent"]
    assert extracted_intent is not None
    assert extracted_intent.origin_utterance == "삼성전자 최근 3개월 분석해줘"
    assert update["stock_identification_status"] == "SEARCH_REQUIRED"
    assert update["resolved_stock"] is None
    assert should_search_stock(update) is True
    assert model.calls[0][0]["content"] == STOCK_ANALYSIS_INTENT_PROMPT


async def test_intent_node_resolves_only_explicit_six_digit_symbol() -> None:
    model = FakeIntentModel(intent(stock=None, symbol="005930"))

    update = await stock_analysis_intent_node(
        {"messages": [HumanMessage(content="005930 분석해줘")]},
        model=model,
    )

    resolved_stock = update["resolved_stock"]
    assert update["stock_identification_status"] == "RESOLVED"
    assert resolved_stock is not None
    assert resolved_stock.symbol == "005930"
    assert resolved_stock.name is None
    assert resolved_stock.source == "USER_SYMBOL"
    assert should_search_stock(update) is False


async def test_name_and_symbol_are_searched_to_verify_their_relationship() -> None:
    model = FakeIntentModel(intent(symbol="005930"))

    update = await stock_analysis_intent_node(
        {"messages": [HumanMessage(content="삼성전자 005930 분석해줘")]},
        model=model,
    )

    assert update["stock_identification_status"] == "SEARCH_REQUIRED"
    assert update["resolved_stock"] is None
    assert should_search_stock(update) is True


async def test_intent_node_passes_only_recent_conversation_messages() -> None:
    model = FakeIntentModel(intent())
    state: GraphState = {
        "messages": [
            HumanMessage(content="삼성전자 알려줘"),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_stock_quote",
                        "args": {"symbol": "005930"},
                        "id": "call-old",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="현재가를 확인했습니다."),
            HumanMessage(content="추세도 알려줘"),
        ]
    }

    await stock_analysis_intent_node(state, model=model)

    sent = model.calls[0]
    assert [message.text for message in sent[1:]] == [
        "삼성전자 알려줘",
        "현재가를 확인했습니다.",
        "추세도 알려줘",
    ]


async def test_intent_node_accepts_dictionary_output_and_clears_old_identity() -> None:
    model = FakeIntentModel(
        {
            "origin_utterance": "무시될 문장",
            "stock": "SK하이닉스",
            "aspects": ["QUOTE_PRICE"],
        }
    )
    state: GraphState = {
        "messages": [HumanMessage(content="SK하이닉스 현재가")],
        "stock_identification_status": "RESOLVED",
        "stock_search_candidates": (),
        "stock_identification_error": "이전 오류",
    }

    update = await stock_analysis_intent_node(state, model=model)

    extracted_intent = update["stock_analysis_intent"]
    assert extracted_intent is not None
    assert extracted_intent.stock == "SK하이닉스"
    assert extracted_intent.aspects == ("QUOTE_PRICE",)
    assert extracted_intent.origin_utterance == "SK하이닉스 현재가"
    assert update["stock_search_candidates"] == ()
    assert update["stock_identification_error"] is None


async def test_intent_node_requires_user_message() -> None:
    model = FakeIntentModel(intent())

    with pytest.raises(ValueError, match="사용자 메시지"):
        await stock_analysis_intent_node(
            {"messages": [AIMessage(content="분석할 종목을 말씀해 주세요.")]},
            model=model,
        )

    assert model.calls == []


async def test_created_intent_node_uses_bound_model() -> None:
    model = FakeIntentModel(intent())
    node = create_stock_analysis_intent_node(model)

    update = await node({"messages": [HumanMessage(content="삼성전자 분석")]})

    extracted_intent = update["stock_analysis_intent"]
    assert extracted_intent is not None
    assert extracted_intent.stock == "삼성전자"
    assert len(model.calls) == 1


async def test_search_tool_call_is_deterministic() -> None:
    state: GraphState = {
        "stock_analysis_intent": intent(),
        "stock_identification_status": "SEARCH_REQUIRED",
    }

    update = await stock_search_tool_call_node(state)

    (call,) = update["messages"][0].tool_calls
    assert call["name"] == "search_stock"
    assert call["args"] == {"query": "삼성전자", "limit": SEARCH_STOCK_LIMIT}
    assert call["id"] is not None
    assert call["id"].startswith("call_")


@pytest.mark.parametrize(
    "state",
    [
        {},
        {
            "stock_analysis_intent": intent(stock=None, symbol="005930"),
            "stock_identification_status": "RESOLVED",
        },
        {
            "stock_analysis_intent": intent(),
            "stock_identification_status": "RESOLVED",
        },
    ],
    ids=["missing-intent", "symbol-only", "already-resolved"],
)
async def test_search_tool_call_rejects_state_that_does_not_need_search(
    state: GraphState,
) -> None:
    with pytest.raises(ValueError):
        await stock_search_tool_call_node(state)


def test_exact_name_search_result_resolves_symbol_with_provenance() -> None:
    update = resolve_stock_search_result(search_state([SAMSUNG, SAMSUNG_BIO]))

    resolved_stock = update["resolved_stock"]
    assert update["stock_identification_status"] == "RESOLVED"
    assert resolved_stock is not None
    assert resolved_stock.model_dump() == {
        **SAMSUNG,
        "source": "SEARCH_RESULT",
    }
    assert len(update["stock_search_candidates"]) == 2


def test_partial_name_result_remains_ambiguous_even_with_one_candidate() -> None:
    state = search_state(
        [SAMSUNG],
        stock_intent=intent(stock="삼성", symbol=None),
    )

    update = resolve_stock_search_result(state)

    assert update["stock_identification_status"] == "AMBIGUOUS"
    assert update["resolved_stock"] is None


def test_explicit_name_and_symbol_must_match_same_search_candidate() -> None:
    matching = search_state(
        [SAMSUNG],
        stock_intent=intent(symbol="005930"),
    )
    conflicting = search_state(
        [SAMSUNG],
        stock_intent=intent(symbol="000660"),
    )

    matched = resolve_stock_search_result(matching)
    mismatched = resolve_stock_search_result(conflicting)

    matched_stock = matched["resolved_stock"]
    assert matched["stock_identification_status"] == "RESOLVED"
    assert matched_stock is not None
    assert matched_stock.symbol == "005930"
    assert mismatched["stock_identification_status"] == "MISMATCH"
    assert mismatched["resolved_stock"] is None


def test_empty_search_result_is_not_found() -> None:
    update = resolve_stock_search_result(search_state([]))

    assert update["stock_identification_status"] == "NOT_FOUND"
    assert update["stock_search_candidates"] == ()
    assert update["resolved_stock"] is None


@pytest.mark.parametrize(
    "message",
    [
        ToolMessage(content="not-json", tool_call_id="call-search", name="search_stock"),
        tool_result({"ok": True, "data": {}}, name="search_stock"),
        tool_result(
            {"ok": True, "data": {"results": [{"symbol": "5930", "name": "삼성"}]}}
        ),
        tool_result(
            {"ok": True, "data": {"results": [SAMSUNG, SAMSUNG]}},
        ),
        tool_result({"ok": True, "data": {"results": [SAMSUNG]}}, name="get_stock_quote"),
    ],
    ids=["non-json", "missing-results", "invalid-symbol", "duplicate-symbol", "wrong-tool"],
)
def test_invalid_search_contract_never_resolves_symbol(message: ToolMessage) -> None:
    state: GraphState = {"stock_analysis_intent": intent(), "messages": [message]}

    update = resolve_stock_search_result(state)

    assert update["stock_identification_status"] == "INVALID_RESULT"
    assert update["resolved_stock"] is None


def test_search_error_is_preserved_without_resolving_symbol() -> None:
    message = tool_result(
        {
            "ok": False,
            "error": {
                "code": "SEARCH_UNAVAILABLE",
                "message": "종목 검색에 실패했습니다.",
            },
        }
    )
    state: GraphState = {"stock_analysis_intent": intent(), "messages": [message]}

    update = resolve_stock_search_result(state)

    assert update["stock_identification_status"] == "SEARCH_FAILED"
    assert update["stock_identification_error"] == "종목 검색에 실패했습니다."
    assert update["resolved_stock"] is None


async def test_search_result_node_delegates_to_contract_parser() -> None:
    update = await stock_search_result_node(search_state([SAMSUNG]))

    resolved_stock = update["resolved_stock"]
    assert update["stock_identification_status"] == "RESOLVED"
    assert resolved_stock is not None
    assert resolved_stock.symbol == "005930"
