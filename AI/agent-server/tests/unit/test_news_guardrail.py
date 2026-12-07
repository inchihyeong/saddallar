"""뉴스 Intent 추출과 검색 조건 Guardrail 테스트."""

from datetime import date
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.graph.nodes.news_guardrail import (
    NEWS_INTENT_REQUIRED_REPLY,
    UNKNOWN_NEWS_REPLY,
    create_news_guardrail_node,
    missing_news_slots,
    news_guardrail_node,
    news_guardrail_reply_node,
    render_news_guardrail_reply,
    should_block_news,
)
from app.graph.nodes.news_search import NewsSearchQueryError, build_news_search_query
from app.graph.state import GraphState, NewsIntent
from app.prompts.news import news_intent_prompt

TODAY = date(2026, 9, 16)


class FakeIntentModel:
    def __init__(self, response: Any = None):
        self.response = response
        self.calls: list[list[Any]] = []

    async def ainvoke(self, messages: list[Any]) -> Any:
        self.calls.append(messages)
        return self.response


def intent(kind: str, **overrides: Any) -> NewsIntent:
    values: dict[str, Any] = {"kind": kind, "origin_utterance": "뉴스 알려줘"}
    values.update(overrides)
    return NewsIntent(**values)


def guarded_state(intent: NewsIntent) -> GraphState:
    return {"news_intent": intent, "news_missing_slots": missing_news_slots(intent)}


PASSING_INTENTS = [
    intent("STOCK_NEWS", stock="삼성전자"),
    intent("STOCK_NEWS", symbol="005930"),
    intent("MARKET_NEWS"),
    intent("TOPIC_NEWS", keywords=("반도체 수출",)),
    intent("IMPACT_ANALYSIS", stock="삼성전자"),
    intent("IMPACT_ANALYSIS", keywords=("관세 인상",)),
]
BLOCKED_INTENTS = [
    intent("STOCK_NEWS"),
    intent("TOPIC_NEWS"),
    intent("IMPACT_ANALYSIS"),
    intent("UNKNOWN"),
]


@pytest.mark.parametrize(
    ("news_intent", "expected"),
    [
        (intent("STOCK_NEWS"), ("stock",)),
        (intent("STOCK_NEWS", stock="삼성전자"), ()),
        (intent("STOCK_NEWS", symbol="005930"), ()),
        (intent("MARKET_NEWS"), ()),
        (intent("TOPIC_NEWS"), ("keywords",)),
        (intent("TOPIC_NEWS", keywords=("반도체",)), ()),
        (intent("IMPACT_ANALYSIS"), ("target",)),
        (intent("IMPACT_ANALYSIS", stock="삼성전자"), ()),
        (intent("IMPACT_ANALYSIS", keywords=("관세",)), ()),
    ],
)
def test_missing_slots_match_required_search_conditions(
    news_intent: NewsIntent,
    expected: tuple[str, ...],
) -> None:
    assert missing_news_slots(news_intent) == expected


@pytest.mark.parametrize("news_intent", PASSING_INTENTS)
def test_passing_intent_can_build_search_query(news_intent: NewsIntent) -> None:
    """Guardrail을 통과한 Intent는 검색 노드에서 예외를 만들지 않아야 한다."""
    assert should_block_news(guarded_state(news_intent)) is False
    assert build_news_search_query(news_intent, current_date=TODAY)


@pytest.mark.parametrize("news_intent", BLOCKED_INTENTS)
def test_blocked_intent_would_fail_in_search_node(news_intent: NewsIntent) -> None:
    """차단 조건은 검색 노드가 예외를 던지는 조건과 일치해야 한다."""
    assert should_block_news(guarded_state(news_intent)) is True
    with pytest.raises(NewsSearchQueryError):
        build_news_search_query(news_intent, current_date=TODAY)


def test_missing_intent_is_blocked() -> None:
    assert should_block_news({}) is True
    assert render_news_guardrail_reply({}) == NEWS_INTENT_REQUIRED_REPLY


def test_unknown_intent_reply_lists_supported_news_requests() -> None:
    reply = render_news_guardrail_reply(guarded_state(intent("UNKNOWN")))

    assert reply == UNKNOWN_NEWS_REPLY
    assert "영향 분석" in reply


@pytest.mark.parametrize(
    ("news_intent", "expected_label"),
    [
        (intent("STOCK_NEWS"), "종목명 또는 종목코드"),
        (intent("TOPIC_NEWS"), "찾으시는 주제나 키워드"),
        (intent("IMPACT_ANALYSIS"), "영향을 분석할 종목 또는 주제"),
    ],
)
def test_missing_slot_reply_asks_for_the_missing_condition(
    news_intent: NewsIntent,
    expected_label: str,
) -> None:
    reply = render_news_guardrail_reply(guarded_state(news_intent))

    assert reply == f"뉴스를 찾으려면 다음 정보를 말씀해 주세요: {expected_label}."


def test_intent_prompt_fixes_today_for_relative_dates() -> None:
    prompt = news_intent_prompt(TODAY)

    assert "2026-09-16(KST)" in prompt
    assert "추측하지 말고" in prompt
    assert "IMPACT_ANALYSIS" in prompt


async def test_guardrail_node_pins_origin_utterance_and_injects_today() -> None:
    model = FakeIntentModel(
        intent("STOCK_NEWS", origin_utterance="모델이 바꾼 발화", stock="삼성전자")
    )
    state: GraphState = {"messages": [HumanMessage(content="삼성전자 뉴스 알려줘")]}

    update = await news_guardrail_node(
        state,
        model=model,
        current_date_provider=lambda: TODAY,
    )

    assert update["news_intent"].origin_utterance == "삼성전자 뉴스 알려줘"
    assert update["news_missing_slots"] == ()
    assert "2026-09-16" in model.calls[0][0]["content"]


async def test_guardrail_node_reports_missing_slot_without_blocking_state() -> None:
    model = FakeIntentModel(intent("TOPIC_NEWS"))
    state: GraphState = {"messages": [HumanMessage(content="요즘 뉴스 좀 알려줘")]}

    update = await news_guardrail_node(
        state,
        model=model,
        current_date_provider=lambda: TODAY,
    )

    assert update["news_missing_slots"] == ("keywords",)
    assert should_block_news(update) is True


async def test_guardrail_node_passes_recent_conversation_for_follow_up() -> None:
    model = FakeIntentModel(intent("IMPACT_ANALYSIS", stock="삼성전자"))
    state: GraphState = {
        "messages": [
            HumanMessage(content="삼성전자 뉴스 알려줘"),
            AIMessage(content="", tool_calls=[{"name": "t", "args": {}, "id": "1"}]),
            AIMessage(content="기사 두 건을 찾았습니다."),
            HumanMessage(content="그럼 영향은?"),
        ]
    }

    await news_guardrail_node(state, model=model, current_date_provider=lambda: TODAY)

    # tool_calls가 있는 메시지는 후속 모델 호출의 순서 제약을 깨뜨리므로 제외한다.
    sent = model.calls[0]
    assert len(sent) == 4
    assert [message.text for message in sent[1:]] == [
        "삼성전자 뉴스 알려줘",
        "기사 두 건을 찾았습니다.",
        "그럼 영향은?",
    ]


async def test_guardrail_node_accepts_dictionary_structured_output() -> None:
    model = FakeIntentModel(
        {"kind": "MARKET_NEWS", "origin_utterance": "무시될 발화", "limit": 5}
    )
    state: GraphState = {"messages": [HumanMessage(content="오늘 증시 뉴스")]}

    update = await news_guardrail_node(
        state,
        model=model,
        current_date_provider=lambda: TODAY,
    )

    assert update["news_intent"].kind == "MARKET_NEWS"
    assert update["news_intent"].limit == 5
    assert update["news_intent"].origin_utterance == "오늘 증시 뉴스"


async def test_guardrail_node_requires_user_message() -> None:
    model = FakeIntentModel(intent("MARKET_NEWS"))

    with pytest.raises(ValueError, match="사용자 메시지"):
        await news_guardrail_node({"messages": [AIMessage(content="안녕하세요")]}, model=model)

    assert model.calls == []


async def test_guardrail_reply_node_returns_single_message() -> None:
    update = await news_guardrail_reply_node(guarded_state(intent("UNKNOWN")))

    assert [message.text for message in update["messages"]] == [UNKNOWN_NEWS_REPLY]


async def test_created_guardrail_node_uses_bound_dependencies() -> None:
    model = FakeIntentModel(intent("MARKET_NEWS"))
    node = create_news_guardrail_node(model, current_date_provider=lambda: TODAY)

    update = await node({"messages": [HumanMessage(content="시장 뉴스")]})

    assert update["news_intent"].kind == "MARKET_NEWS"
    assert "2026-09-16" in model.calls[0][0]["content"]
