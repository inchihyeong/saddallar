"""검증된 뉴스 기사를 구조화된 요약으로 변환."""

import json
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol, cast

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError

from app.clients.llm import get_llm
from app.config import get_settings
from app.graph.state import (
    GraphState,
    NewsArticle,
    NewsArticleSummary,
    NewsSummary,
)
from app.prompts.news import NEWS_SUMMARY_PROMPT

EMPTY_NEWS_SUMMARY = "조건에 맞는 검증된 뉴스 기사를 찾지 못했습니다."


class NewsSummaryError(ValueError):
    """뉴스 요약 입력 또는 구조화 출력 계약 오류."""


class ArticleSummaryDraft(BaseModel):
    """LLM이 생성하는 기사 번호별 요약."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    article_number: PositiveInt
    summary: str = Field(min_length=1, max_length=600)


class NewsSummaryDraft(BaseModel):
    """LLM이 반환해야 하는 최소 구조화 출력."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    overview: str = Field(min_length=1, max_length=1_000)
    articles: tuple[ArticleSummaryDraft, ...]


class SummaryModel(Protocol):
    async def ainvoke(self, messages: Any) -> Any: ...


def build_news_summary_input(articles: Sequence[NewsArticle]) -> str:
    """검증된 기사에서 요약에 필요한 최소 필드만 JSON으로 직렬화한다."""
    payload = {
        "articles": [
            {
                "article_number": index,
                "title": article.title,
                "published_at": article.published_at.isoformat(),
                "publisher": article.publisher,
                "source_summary": article.summary or "제공되지 않음",
            }
            for index, article in enumerate(articles, start=1)
        ]
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _validate_draft(value: Any) -> NewsSummaryDraft:
    if isinstance(value, NewsSummaryDraft):
        return value
    try:
        return NewsSummaryDraft.model_validate(value)
    except ValidationError as exc:
        raise NewsSummaryError("뉴스 요약 구조화 출력 형식이 올바르지 않습니다.") from exc


def _merge_summary(
    articles: Sequence[NewsArticle],
    draft: NewsSummaryDraft,
) -> NewsSummary:
    expected_numbers = set(range(1, len(articles) + 1))
    actual_numbers = [item.article_number for item in draft.articles]
    if len(actual_numbers) != len(set(actual_numbers)):
        raise NewsSummaryError("뉴스 요약에 중복된 article_number가 있습니다.")
    if set(actual_numbers) != expected_numbers:
        raise NewsSummaryError("뉴스 요약의 article_number가 입력 기사와 일치하지 않습니다.")

    summaries = {item.article_number: item.summary for item in draft.articles}
    return NewsSummary(
        overview=draft.overview,
        articles=tuple(
            NewsArticleSummary(
                title=article.title,
                published_at=article.published_at,
                publisher=article.publisher,
                url=article.url,
                summary=summaries[index],
            )
            for index, article in enumerate(articles, start=1)
        ),
    )


async def news_summary_node(
    state: GraphState,
    *,
    model: SummaryModel | None = None,
) -> dict[str, NewsSummary]:
    """검증된 기사만 LLM에 전달하고 메타데이터와 구조화 요약을 결합한다."""
    if "news_articles" not in state:
        raise NewsSummaryError("뉴스 요약에는 필터링된 기사 목록이 필요합니다.")
    articles = state["news_articles"]
    if not articles:
        return {
            "news_summary": NewsSummary(overview=EMPTY_NEWS_SUMMARY, articles=()),
        }

    resolved_model = model
    if resolved_model is None:
        settings = get_settings()
        resolved_model = cast(
            SummaryModel,
            get_llm(settings.llm_model_utility).with_structured_output(NewsSummaryDraft),
        )

    messages = [
        SystemMessage(content=NEWS_SUMMARY_PROMPT),
        HumanMessage(content=build_news_summary_input(articles)),
    ]
    try:
        response = await resolved_model.ainvoke(messages)
    except Exception as exc:
        raise NewsSummaryError("뉴스 요약 모델 호출에 실패했습니다.") from exc
    return {"news_summary": _merge_summary(articles, _validate_draft(response))}


def create_news_summary_node(
    model: SummaryModel,
) -> Callable[[GraphState], Awaitable[dict[str, NewsSummary]]]:
    """테스트와 그래프 조립에서 요약 모델을 고정한 노드를 만든다."""

    async def node(state: GraphState) -> dict[str, NewsSummary]:
        return await news_summary_node(state, model=model)

    return node
