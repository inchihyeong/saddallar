"""뉴스 검색 요약 프롬프트와 구조화 출력 노드 테스트."""

import json
from datetime import datetime
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from app.graph.nodes.news_search import KOREA_TIMEZONE
from app.graph.nodes.news_summary import (
    EMPTY_NEWS_SUMMARY,
    ArticleSummaryDraft,
    NewsSummaryDraft,
    NewsSummaryError,
    build_news_summary_input,
    create_news_summary_node,
    news_summary_node,
)
from app.graph.state import NewsArticle
from app.prompts.news import NEWS_SUMMARY_PROMPT


class FakeSummaryModel:
    def __init__(self, response: Any = None, error: Exception | None = None):
        self.response = response
        self.error = error
        self.calls: list[list[Any]] = []

    async def ainvoke(self, messages: list[Any]) -> Any:
        self.calls.append(messages)
        if self.error is not None:
            raise self.error
        return self.response


def news_article(
    title: str,
    url: str,
    *,
    hour: int,
    summary: str | None = "검색 단계 요약",
) -> NewsArticle:
    return NewsArticle(
        title=title,
        published_at=datetime(2026, 9, 16, hour, 0, tzinfo=KOREA_TIMEZONE),
        publisher="테스트경제",
        url=url,
        summary=summary,
    )


def test_summary_prompt_forbids_unsupported_content_and_metadata_rewrite() -> None:
    assert "입력에 없는 사실" in NEWS_SUMMARY_PROMPT
    assert "매수·매도 권유" in NEWS_SUMMARY_PROMPT
    assert "뉴스 영향 분석" in NEWS_SUMMARY_PROMPT
    assert "제목, 언론사, 발행 시각, URL은 출력하지 마세요" in NEWS_SUMMARY_PROMPT
    assert "외부 데이터" in NEWS_SUMMARY_PROMPT


def test_summary_input_contains_minimum_fields_without_url() -> None:
    article = news_article(
        "삼성전자 신제품 공개",
        "https://news.example/article/100001",
        hour=10,
    )

    payload = json.loads(build_news_summary_input((article,)))

    assert payload == {
        "articles": [
            {
                "article_number": 1,
                "title": "삼성전자 신제품 공개",
                "published_at": "2026-09-16T10:00:00+09:00",
                "publisher": "테스트경제",
                "source_summary": "검색 단계 요약",
            }
        ]
    }


async def test_summary_node_preserves_verified_metadata_and_input_order() -> None:
    articles = (
        news_article("첫 번째", "https://news.example/article/100001", hour=11),
        news_article("두 번째", "https://news.example/article/200002", hour=10),
    )
    model = FakeSummaryModel(
        NewsSummaryDraft(
            overview="두 기사는 반도체 업계 소식을 다룹니다.",
            articles=(
                ArticleSummaryDraft(article_number=2, summary="두 번째 기사 요약"),
                ArticleSummaryDraft(article_number=1, summary="첫 번째 기사 요약"),
            ),
        )
    )

    update = await news_summary_node({"news_articles": articles}, model=model)

    summary = update["news_summary"]
    assert [item.title for item in summary.articles] == ["첫 번째", "두 번째"]
    assert [item.summary for item in summary.articles] == [
        "첫 번째 기사 요약",
        "두 번째 기사 요약",
    ]
    assert summary.articles[0].url == articles[0].url
    assert summary.articles[0].published_at == articles[0].published_at
    assert len(model.calls) == 1
    assert isinstance(model.calls[0][0], SystemMessage)
    assert isinstance(model.calls[0][1], HumanMessage)


async def test_summary_node_accepts_dictionary_structured_output() -> None:
    article = news_article("기사", "https://news.example/article/100001", hour=10)
    model = FakeSummaryModel(
        {
            "overview": "전체 요약",
            "articles": [{"article_number": 1, "summary": "기사 요약"}],
        }
    )

    update = await news_summary_node({"news_articles": (article,)}, model=model)

    assert update["news_summary"].articles[0].summary == "기사 요약"


@pytest.mark.parametrize(
    "draft",
    [
        NewsSummaryDraft(
            overview="요약",
            articles=(
                ArticleSummaryDraft(article_number=1, summary="첫 요약"),
                ArticleSummaryDraft(article_number=1, summary="중복 요약"),
            ),
        ),
        NewsSummaryDraft(
            overview="요약",
            articles=(ArticleSummaryDraft(article_number=2, summary="잘못된 번호"),),
        ),
        NewsSummaryDraft(overview="요약", articles=()),
    ],
)
async def test_summary_node_rejects_mismatched_article_numbers(draft: NewsSummaryDraft) -> None:
    article = news_article("기사", "https://news.example/article/100001", hour=10)

    with pytest.raises(NewsSummaryError, match="article_number"):
        await news_summary_node({"news_articles": (article,)}, model=FakeSummaryModel(draft))


async def test_empty_articles_return_deterministic_summary_without_model_call() -> None:
    model = FakeSummaryModel(error=AssertionError("호출되면 안 됨"))

    update = await news_summary_node({"news_articles": ()}, model=model)

    assert update["news_summary"].overview == EMPTY_NEWS_SUMMARY
    assert update["news_summary"].articles == ()
    assert model.calls == []


async def test_summary_node_requires_filtered_articles_key() -> None:
    with pytest.raises(NewsSummaryError, match="필터링된 기사"):
        await news_summary_node({}, model=FakeSummaryModel())


async def test_summary_node_wraps_model_failure() -> None:
    article = news_article("기사", "https://news.example/article/100001", hour=10)
    model = FakeSummaryModel(error=RuntimeError("internal model detail"))

    with pytest.raises(NewsSummaryError, match="모델 호출에 실패") as exc_info:
        await news_summary_node({"news_articles": (article,)}, model=model)

    assert "internal model detail" not in str(exc_info.value)


async def test_created_summary_node_uses_bound_model() -> None:
    article = news_article("기사", "https://news.example/article/100001", hour=10)
    model = FakeSummaryModel(
        NewsSummaryDraft(
            overview="전체 요약",
            articles=(ArticleSummaryDraft(article_number=1, summary="기사 요약"),),
        )
    )
    node = create_news_summary_node(model)

    update = await node({"news_articles": (article,)})

    assert update["news_summary"].overview == "전체 요약"
    assert len(model.calls) == 1
