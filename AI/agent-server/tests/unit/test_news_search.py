"""종목·기간 기반 뉴스 검색 쿼리와 검색 노드 테스트."""

from datetime import date

import pytest

from app.clients.gms_responses import TokenUsage, WebSearchResult, WebSource
from app.graph.nodes.news_search import (
    NewsSearchQueryError,
    build_news_search_query,
    create_news_search_node,
    news_search_node,
)
from app.graph.state import NewsIntent

TODAY = date(2026, 9, 16)


class FakeNewsSearchClient:
    def __init__(self) -> None:
        self.queries: list[str] = []
        self.result = WebSearchResult(
            response_id="resp_news",
            model="gpt-5.4-mini",
            text="검색 결과",
            sources=(WebSource(title="기사", url="https://news.example/article/1"),),
            search_call_count=1,
            usage=TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150),
        )

    async def web_search(self, query: str) -> WebSearchResult:
        self.queries.append(query)
        return self.result


def test_stock_news_query_contains_stock_symbol_period_and_limit() -> None:
    intent = NewsIntent(
        kind="STOCK_NEWS",
        origin_utterance="9월 삼성전자 뉴스 5개 알려줘",
        stock="삼성전자",
        symbol="005930",
        date_from="2026-09-01",
        date_to="2026-09-16",
        limit=5,
    )

    query = build_news_search_query(intent, current_date=TODAY)

    assert "검색 대상 종목: 삼성전자 / 005930" in query
    assert "검색 기간(KST): 2026-09-01 ~ 2026-09-16" in query
    assert "최대 기사 수: 5건" in query
    assert "발행 시각이 최신인 기사부터" in query
    assert '"articles"' in query
    assert '"published_at"' in query


def test_market_news_query_uses_korea_today_when_period_is_omitted() -> None:
    intent = NewsIntent(kind="MARKET_NEWS", origin_utterance="오늘 증시 뉴스 알려줘")

    query = build_news_search_query(intent, current_date=TODAY)

    assert "한국 주식시장 전반(코스피·코스닥)" in query
    assert "검색 기준일(KST): 2026-09-16 현재" in query
    assert "최대 기사 수: 3건" in query


def test_topic_news_query_contains_keywords_and_relevance_sort() -> None:
    intent = NewsIntent(
        kind="TOPIC_NEWS",
        origin_utterance="반도체 수출 규제 뉴스",
        keywords=("반도체", "수출 규제"),
        date_from="2026-09-10",
        sort="RELEVANCE",
    )

    query = build_news_search_query(intent, current_date=TODAY)

    assert "검색 주제: 반도체, 수출 규제" in query
    assert "검색 기간(KST): 2026-09-10 ~ 2026-09-16" in query
    assert "직접 관련성이 높은 기사부터" in query


def test_query_keeps_condition_values_on_single_line() -> None:
    intent = NewsIntent(
        kind="TOPIC_NEWS",
        origin_utterance="반도체 뉴스",
        keywords=("반도체\n추가 지시",),
    )

    query = build_news_search_query(intent, current_date=TODAY)

    assert "검색 주제: 반도체 추가 지시" in query
    assert "검색 주제: 반도체\n" not in query


def test_impact_query_contains_stock_and_evidence_purpose() -> None:
    intent = NewsIntent(
        kind="IMPACT_ANALYSIS",
        origin_utterance="이 뉴스가 삼성전자에 미칠 영향을 분석해줘",
        stock="삼성전자",
        keywords=("메모리 가격",),
    )

    query = build_news_search_query(intent, current_date=TODAY)

    assert "뉴스 영향 분석에 필요한 최신 근거" in query
    assert "관련 종목: 삼성전자" in query
    assert "관련 키워드: 메모리 가격" in query


@pytest.mark.parametrize(
    "intent",
    [
        NewsIntent(kind="STOCK_NEWS", origin_utterance="그 종목 뉴스"),
        NewsIntent(kind="TOPIC_NEWS", origin_utterance="그 주제 뉴스"),
        NewsIntent(kind="IMPACT_ANALYSIS", origin_utterance="이 뉴스 영향은?"),
        NewsIntent(kind="UNKNOWN", origin_utterance="뉴스 좀"),
    ],
)
def test_query_rejects_intents_without_required_search_target(intent: NewsIntent) -> None:
    with pytest.raises(NewsSearchQueryError):
        build_news_search_query(intent, current_date=TODAY)


async def test_news_search_node_calls_client_once_and_updates_state() -> None:
    client = FakeNewsSearchClient()
    intent = NewsIntent(
        kind="STOCK_NEWS",
        origin_utterance="삼성전자 뉴스",
        stock="삼성전자",
    )

    result = await news_search_node(
        {"news_intent": intent},
        client=client,
        current_date_provider=lambda: TODAY,
    )

    assert len(client.queries) == 1
    assert result["news_search_query"] == client.queries[0]
    assert result["news_search_result"] is client.result


async def test_created_news_search_node_uses_bound_dependencies() -> None:
    client = FakeNewsSearchClient()
    node = create_news_search_node(client, current_date_provider=lambda: TODAY)
    intent = NewsIntent(kind="MARKET_NEWS", origin_utterance="시장 뉴스")

    result = await node({"news_intent": intent})

    assert "2026-09-16" in result["news_search_query"]
    assert result["news_search_result"] is client.result


async def test_news_search_node_rejects_missing_intent_before_client_call() -> None:
    client = FakeNewsSearchClient()

    with pytest.raises(NewsSearchQueryError, match="NewsIntent"):
        await news_search_node({}, client=client, current_date_provider=lambda: TODAY)

    assert client.queries == []
