"""뉴스 Intent와 LangGraph State 계약 테스트."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.graph.state import GraphState, NewsIntent


@pytest.mark.parametrize(
    "kind",
    ["STOCK_NEWS", "MARKET_NEWS", "TOPIC_NEWS", "IMPACT_ANALYSIS", "UNKNOWN"],
)
def test_news_intent_accepts_supported_kinds(kind: str) -> None:
    intent = NewsIntent(kind=kind, origin_utterance="최신 뉴스 알려줘")

    assert intent.kind == kind


def test_stock_news_preserves_only_explicit_search_conditions() -> None:
    intent = NewsIntent(
        kind="STOCK_NEWS",
        origin_utterance="9월 1일부터 삼성전자 뉴스 5개 알려줘",
        stock=" 삼성전자 ",
        symbol="005930",
        date_from="2026-09-01",
        date_to="2026-09-16",
        limit=5,
    )

    assert intent.stock == "삼성전자"
    assert intent.symbol == "005930"
    assert intent.date_from == date(2026, 9, 1)
    assert intent.date_to == date(2026, 9, 16)
    assert intent.limit == 5
    assert intent.sort == "LATEST"
    assert intent.keywords == ()


def test_topic_news_preserves_keywords_and_relevance_sort() -> None:
    intent = NewsIntent(
        kind="TOPIC_NEWS",
        origin_utterance="반도체 수출 규제 관련 뉴스 찾아줘",
        keywords=("반도체", "수출 규제"),
        sort="RELEVANCE",
    )

    assert intent.keywords == ("반도체", "수출 규제")
    assert intent.sort == "RELEVANCE"


def test_news_intent_allows_partial_slots_for_follow_up() -> None:
    intent = NewsIntent(kind="STOCK_NEWS", origin_utterance="그 종목 뉴스도 알려줘")

    assert intent.stock is None
    assert intent.symbol is None


def test_graph_state_accepts_news_intent() -> None:
    intent = NewsIntent(kind="MARKET_NEWS", origin_utterance="오늘 증시 뉴스 알려줘")
    state: GraphState = {"news_intent": intent}

    assert state["news_intent"] is intent


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "STOCK_NEWS", "origin_utterance": ""},
        {"kind": "DISCLOSURE", "origin_utterance": "삼성전자 공시 알려줘"},
        {"kind": "STOCK_NEWS", "origin_utterance": "뉴스", "symbol": "5930"},
        {"kind": "MARKET_NEWS", "origin_utterance": "뉴스", "limit": 0},
        {"kind": "MARKET_NEWS", "origin_utterance": "뉴스", "limit": 11},
        {"kind": "TOPIC_NEWS", "origin_utterance": "뉴스", "keywords": ("",)},
        {"kind": "TOPIC_NEWS", "origin_utterance": "뉴스", "sort": "POPULAR"},
        {
            "kind": "TOPIC_NEWS",
            "origin_utterance": "뉴스",
            "date_from": "2026-09-17",
            "date_to": "2026-09-16",
        },
        {"kind": "UNKNOWN", "origin_utterance": "뉴스", "unexpected": True},
    ],
)
def test_news_intent_rejects_invalid_contract_values(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        NewsIntent.model_validate(payload)
