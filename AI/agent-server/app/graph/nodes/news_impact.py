"""검증된 뉴스 요약을 근거로 구조화된 잠재 영향 분석 생성."""

import json
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, cast

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError

from app.clients.llm import get_llm
from app.graph.state import (
    GraphState,
    NewsImpactAnalysis,
    NewsImpactCaveat,
    NewsImpactConfidence,
    NewsImpactDirection,
    NewsImpactFactor,
    NewsImpactHorizon,
    NewsIntent,
    NewsSummary,
)
from app.prompts.news import NEWS_IMPACT_PROMPT

EMPTY_IMPACT_SUMMARY = "검증된 뉴스가 없어 잠재적 영향을 분석할 수 없습니다."
EMPTY_IMPACT_CAVEAT = "관련 기사를 확보한 뒤 다시 분석해야 합니다."


class NewsImpactError(ValueError):
    """뉴스 영향 분석 입력 또는 구조화 출력 계약 오류."""


class ImpactFactorDraft(BaseModel):
    """LLM이 반환하는 근거 기사 연결 영향 요인."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    factor: str = Field(min_length=1, max_length=300)
    direction: NewsImpactDirection
    horizon: NewsImpactHorizon
    rationale: str = Field(min_length=1, max_length=800)
    article_numbers: tuple[PositiveInt, ...] = Field(min_length=1)


class NewsImpactDraft(BaseModel):
    """LLM이 생성해야 하는 영향 분석의 최소 구조."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    overall_direction: NewsImpactDirection
    confidence: NewsImpactConfidence
    summary: str = Field(min_length=1, max_length=1_000)
    factors: tuple[ImpactFactorDraft, ...] = ()
    caveats: tuple[NewsImpactCaveat, ...] = Field(min_length=1)


class ImpactModel(Protocol):
    async def ainvoke(self, messages: Any) -> Any: ...


def _clean(value: str) -> str:
    return " ".join(value.split())


def impact_target(intent: NewsIntent) -> str:
    """사용자가 명시한 종목과 주제만으로 영향 분석 대상을 만든다."""
    stock_values = [_clean(value) for value in (intent.stock, intent.symbol) if value]
    target_parts: list[str] = []
    if stock_values:
        target_parts.append(" / ".join(stock_values))
    if intent.keywords:
        target_parts.append(", ".join(_clean(keyword) for keyword in intent.keywords))
    if not target_parts:
        raise NewsImpactError("영향 분석에는 종목이나 주제 키워드가 필요합니다.")
    return " | ".join(target_parts)


def build_news_impact_input(intent: NewsIntent, summary: NewsSummary) -> str:
    """영향 분석에 필요한 대상과 검증 기사 요약만 직렬화한다."""
    payload = {
        "target": impact_target(intent),
        "articles": [
            {
                "article_number": index,
                "title": article.title,
                "published_at": article.published_at.isoformat(),
                "publisher": article.publisher,
                "summary": article.summary,
            }
            for index, article in enumerate(summary.articles, start=1)
        ],
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _validate_draft(value: Any) -> NewsImpactDraft:
    if isinstance(value, NewsImpactDraft):
        return value
    try:
        return NewsImpactDraft.model_validate(value)
    except ValidationError as exc:
        raise NewsImpactError("뉴스 영향 분석 구조화 출력 형식이 올바르지 않습니다.") from exc


def _merge_impact(
    *,
    target: str,
    article_count: int,
    publisher_count: int,
    draft: NewsImpactDraft,
) -> NewsImpactAnalysis:
    valid_numbers = set(range(1, article_count + 1))
    for factor in draft.factors:
        numbers = list(factor.article_numbers)
        if len(numbers) != len(set(numbers)):
            raise NewsImpactError("영향 요인에 중복된 기사 번호가 있습니다.")
        if not set(numbers) <= valid_numbers:
            raise NewsImpactError("영향 요인의 기사 번호가 입력 기사와 일치하지 않습니다.")

    if draft.overall_direction != "UNCERTAIN" and not draft.factors:
        raise NewsImpactError("방향성이 있는 영향 분석에는 하나 이상의 근거가 필요합니다.")
    if draft.overall_direction == "UNCERTAIN" and draft.confidence != "LOW":
        raise NewsImpactError("불확실한 영향 분석의 신뢰도는 LOW여야 합니다.")
    if (article_count < 2 or publisher_count < 2) and draft.confidence != "LOW":
        raise NewsImpactError("단일 기사 또는 단일 언론사 근거의 신뢰도는 LOW여야 합니다.")

    return NewsImpactAnalysis(
        target=target,
        overall_direction=draft.overall_direction,
        confidence=draft.confidence,
        summary=draft.summary,
        factors=tuple(
            NewsImpactFactor(
                factor=factor.factor,
                direction=factor.direction,
                horizon=factor.horizon,
                rationale=factor.rationale,
                article_numbers=factor.article_numbers,
            )
            for factor in draft.factors
        ),
        caveats=draft.caveats,
    )


async def news_impact_node(
    state: GraphState,
    *,
    model: ImpactModel | None = None,
) -> dict[str, NewsImpactAnalysis]:
    """영향 분석 Intent에 대해 기사 근거가 연결된 구조화 결과를 생성한다."""
    intent = state.get("news_intent")
    if intent is None or intent.kind != "IMPACT_ANALYSIS":
        raise NewsImpactError("뉴스 영향 분석에는 IMPACT_ANALYSIS Intent가 필요합니다.")
    summary = state.get("news_summary")
    if summary is None:
        raise NewsImpactError("뉴스 영향 분석에는 구조화된 뉴스 요약이 필요합니다.")

    target = impact_target(intent)
    if not summary.articles:
        return {
            "news_impact": NewsImpactAnalysis(
                target=target,
                overall_direction="UNCERTAIN",
                confidence="LOW",
                summary=EMPTY_IMPACT_SUMMARY,
                factors=(),
                caveats=(EMPTY_IMPACT_CAVEAT,),
            )
        }

    resolved_model = model
    if resolved_model is None:
        resolved_model = cast(
            ImpactModel,
            get_llm().with_structured_output(NewsImpactDraft),
        )
    messages = [
        SystemMessage(content=NEWS_IMPACT_PROMPT),
        HumanMessage(content=build_news_impact_input(intent, summary)),
    ]
    try:
        response = await resolved_model.ainvoke(messages)
    except Exception as exc:
        raise NewsImpactError("뉴스 영향 분석 모델 호출에 실패했습니다.") from exc

    draft = _validate_draft(response)
    publisher_count = len({article.publisher.casefold() for article in summary.articles})
    return {
        "news_impact": _merge_impact(
            target=target,
            article_count=len(summary.articles),
            publisher_count=publisher_count,
            draft=draft,
        )
    }


def create_news_impact_node(
    model: ImpactModel,
) -> Callable[[GraphState], Awaitable[dict[str, NewsImpactAnalysis]]]:
    """테스트와 그래프 조립에서 영향 분석 모델을 고정한다."""

    async def node(state: GraphState) -> dict[str, NewsImpactAnalysis]:
        return await news_impact_node(state, model=model)

    return node
