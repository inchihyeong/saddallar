"""뉴스 날짜·개별 기사·중복·정렬 필터 테스트."""

import json
from datetime import datetime

import pytest

from app.clients.gms_responses import TokenUsage, WebSearchResult, WebSource
from app.graph.nodes.news_filter import (
    NewsFilterError,
    canonicalize_url,
    filter_news_articles,
    is_individual_article_url,
    news_filter_node,
)
from app.graph.nodes.news_search import KOREA_TIMEZONE
from app.graph.state import NewsIntent

NOW = datetime(2026, 9, 16, 12, 0, tzinfo=KOREA_TIMEZONE)


def article(
    title: str,
    published_at: str,
    url: str,
    *,
    publisher: str = "테스트경제",
) -> dict[str, str]:
    return {
        "title": title,
        "published_at": published_at,
        "publisher": publisher,
        "url": url,
        "summary": f"{title} 요약",
    }


def search_result(payload: object, *urls: str) -> WebSearchResult:
    return WebSearchResult(
        response_id="resp_filter",
        model="gpt-5.4-mini",
        text=json.dumps(payload, ensure_ascii=False),
        sources=tuple(WebSource(title=None, url=url) for url in urls),
        search_call_count=1,
        usage=TokenUsage(),
    )


def test_filter_validates_dates_articles_citations_and_duplicates() -> None:
    first_url = "https://news.example/article/100001"
    second_url = "https://news.example/articles/200002"
    payload = {
        "articles": [
            article(
                "최신 기사",
                "2026-09-16T10:00:00+09:00",
                f"{first_url}?utm_source=openai",
            ),
            article("두 번째 기사", "2026-09-15T09:00:00+09:00", second_url),
            article("최신 기사 재게시", "2026-09-14T09:00:00+09:00", first_url),
            article(
                "기간 밖 기사",
                "2026-08-31T23:59:00+09:00",
                "https://news.example/article/300003",
            ),
            article(
                "목록 페이지",
                "2026-09-16T08:00:00+09:00",
                "https://news.example/news/stock",
            ),
            article(
                "인용되지 않은 기사",
                "2026-09-16T07:00:00+09:00",
                "https://news.example/article/400004",
            ),
            article(
                "미래 기사",
                "2026-09-17T07:00:00+09:00",
                "https://news.example/article/500005",
            ),
            {
                "title": "발행 시각 없는 기사",
                "publisher": "테스트경제",
                "url": "https://news.example/article/600006",
            },
        ]
    }
    intent = NewsIntent(
        kind="STOCK_NEWS",
        origin_utterance="삼성전자 9월 뉴스",
        stock="삼성전자",
        date_from="2026-09-01",
        date_to="2026-09-16",
        limit=5,
    )

    articles, stats = filter_news_articles(
        intent=intent,
        search_text=json.dumps(payload, ensure_ascii=False),
        cited_urls={
            first_url,
            second_url,
            "https://news.example/article/300003",
            "https://news.example/news/stock",
            "https://news.example/article/500005",
            "https://news.example/article/600006",
        },
        current_time=NOW,
    )

    assert [item.title for item in articles] == ["최신 기사", "두 번째 기사"]
    assert articles[0].url == first_url
    assert stats.candidate_count == 8
    assert stats.accepted_count == 2
    assert stats.rejected == {
        "duplicate": 1,
        "future_date": 1,
        "invalid_metadata": 1,
        "non_article_url": 1,
        "outside_period": 1,
        "uncited_url": 1,
    }


def test_relevance_sort_preserves_search_result_order() -> None:
    first_url = "https://news.example/article/100001"
    second_url = "https://news.example/article/200002"
    intent = NewsIntent(
        kind="TOPIC_NEWS",
        origin_utterance="반도체 뉴스",
        keywords=("반도체",),
        sort="RELEVANCE",
    )
    payload = {
        "articles": [
            article("관련도 높은 기사", "2026-09-14T10:00:00+09:00", first_url),
            article("더 최신 기사", "2026-09-16T10:00:00+09:00", second_url),
        ]
    }

    articles, _ = filter_news_articles(
        intent=intent,
        search_text=json.dumps(payload, ensure_ascii=False),
        cited_urls={first_url, second_url},
        current_time=NOW,
    )

    assert [item.title for item in articles] == ["관련도 높은 기사", "더 최신 기사"]


def test_latest_sort_and_limit_are_applied_after_validation() -> None:
    urls = [f"https://news.example/article/{number}" for number in (100001, 200002, 300003)]
    intent = NewsIntent(
        kind="MARKET_NEWS",
        origin_utterance="시장 뉴스 하나",
        limit=1,
    )
    payload = {
        "articles": [
            article("과거", "2026-09-14T10:00:00+09:00", urls[0]),
            article("최신", "2026-09-16T10:00:00+09:00", urls[1]),
            article("중간", "2026-09-15T10:00:00+09:00", urls[2]),
        ]
    }

    articles, stats = filter_news_articles(
        intent=intent,
        search_text=json.dumps(payload, ensure_ascii=False),
        cited_urls=set(urls),
        current_time=NOW,
    )

    assert [item.title for item in articles] == ["최신"]
    assert stats.accepted_count == 1
    assert stats.rejected == {"limit_exceeded": 2}


def test_duplicate_title_is_removed_even_when_urls_differ() -> None:
    urls = {
        "https://news.example/article/100001",
        "https://other.example/story/200002",
    }
    intent = NewsIntent(kind="MARKET_NEWS", origin_utterance="시장 뉴스")
    payload = {
        "articles": [
            article("삼성전자, 신제품 공개", "2026-09-16T10:00:00+09:00", sorted(urls)[0]),
            article("삼성전자 신제품 공개!", "2026-09-16T09:00:00+09:00", sorted(urls)[1]),
        ]
    }

    articles, stats = filter_news_articles(
        intent=intent,
        search_text=json.dumps(payload, ensure_ascii=False),
        cited_urls=urls,
        current_time=NOW,
    )

    assert len(articles) == 1
    assert stats.rejected == {"duplicate": 1}


def test_code_fenced_json_is_accepted() -> None:
    url = "https://news.example/article/100001"
    intent = NewsIntent(kind="MARKET_NEWS", origin_utterance="시장 뉴스")
    payload = json.dumps(
        {"articles": [article("기사", "2026-09-16T10:00:00+09:00", url)]},
        ensure_ascii=False,
    )

    articles, _ = filter_news_articles(
        intent=intent,
        search_text=f"```json\n{payload}\n```",
        cited_urls={url},
        current_time=NOW,
    )

    assert len(articles) == 1


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.hankyung.com/article/2026091546186", True),
        ("https://n.news.naver.com/mnews/article/001/0012345678", True),
        ("https://news.example/read?oid=001&aid=123", True),
        ("https://www.mk.co.kr/news/stock", False),
        ("https://news.example/", False),
        ("javascript:alert(1)", False),
    ],
)
def test_individual_article_url_validation(url: str, expected: bool) -> None:
    assert is_individual_article_url(url) is expected


def test_canonicalize_url_removes_tracking_fragment_and_normalizes_query() -> None:
    url = "HTTPS://News.Example/article/123456/?utm_source=openai&b=2&a=1#content"

    assert canonicalize_url(url) == "https://news.example/article/123456?a=1&b=2"


@pytest.mark.parametrize("text", ["not json", "[]", '{"items": []}'])
def test_filter_rejects_invalid_response_contract(text: str) -> None:
    intent = NewsIntent(kind="MARKET_NEWS", origin_utterance="시장 뉴스")

    with pytest.raises(NewsFilterError):
        filter_news_articles(
            intent=intent,
            search_text=text,
            cited_urls=set(),
            current_time=NOW,
        )


def test_news_filter_node_updates_state_with_verified_articles() -> None:
    url = "https://news.example/article/100001"
    intent = NewsIntent(kind="MARKET_NEWS", origin_utterance="시장 뉴스")
    result = search_result(
        {"articles": [article("기사", "2026-09-16T10:00:00+09:00", url)]},
        f"{url}?utm_source=openai",
    )

    update = news_filter_node(
        {"news_intent": intent, "news_search_result": result},
        current_time_provider=lambda: NOW,
    )

    assert len(update["news_articles"]) == 1
    assert update["news_filter_stats"].accepted_count == 1


def test_news_filter_node_requires_intent_and_search_result() -> None:
    with pytest.raises(NewsFilterError, match="Intent와 검색 결과"):
        news_filter_node({}, current_time_provider=lambda: NOW)
