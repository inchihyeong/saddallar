"""뉴스 영향 분석 프롬프트와 구조화 출력 노드 테스트."""

import json
from datetime import datetime
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from app.graph.nodes.news_impact import (
    EMPTY_IMPACT_SUMMARY,
    ImpactFactorDraft,
    NewsImpactDraft,
    NewsImpactError,
    build_news_impact_input,
    create_news_impact_node,
    impact_target,
    news_impact_node,
)
from app.graph.nodes.news_search import KOREA_TIMEZONE
from app.graph.state import NewsArticleSummary, NewsIntent, NewsSummary
from app.prompts.news import NEWS_IMPACT_PROMPT


class FakeImpactModel:
    def __init__(self, response: Any = None, error: Exception | None = None):
        self.response = response
        self.error = error
        self.calls: list[list[Any]] = []

    async def ainvoke(self, messages: list[Any]) -> Any:
        self.calls.append(messages)
        if self.error is not None:
            raise self.error
        return self.response


def impact_intent() -> NewsIntent:
    return NewsIntent(
        kind="IMPACT_ANALYSIS",
        origin_utterance="메모리 가격 뉴스가 삼성전자에 미칠 영향은?",
        stock="삼성전자",
        symbol="005930",
        keywords=("메모리 가격",),
    )


def summary_article(
    number: int,
    *,
    publisher: str,
) -> NewsArticleSummary:
    return NewsArticleSummary(
        title=f"기사 {number}",
        published_at=datetime(2026, 9, 16, 12 - number, 0, tzinfo=KOREA_TIMEZONE),
        publisher=publisher,
        url=f"https://news.example/article/{number + 100000}",
        summary=f"기사 {number}의 검증된 요약",
    )


def news_summary(*publishers: str) -> NewsSummary:
    return NewsSummary(
        overview="메모리 가격과 삼성전자 관련 기사입니다.",
        articles=tuple(
            summary_article(index, publisher=publisher)
            for index, publisher in enumerate(publishers, start=1)
        ),
    )


def positive_factor(*article_numbers: int) -> ImpactFactorDraft:
    return ImpactFactorDraft(
        factor="메모리 가격 변화",
        direction="POSITIVE",
        horizon="SHORT_TERM",
        rationale="기사에서 언급된 가격 변화가 실적 기대에 긍정적 요인이 될 가능성이 있습니다.",
        article_numbers=article_numbers,
    )


def test_impact_prompt_requires_evidence_and_forbids_investment_advice() -> None:
    assert "입력에 없는 사실" in NEWS_IMPACT_PROMPT
    assert "기사 번호" in NEWS_IMPACT_PROMPT
    assert "매수·매도 권유" in NEWS_IMPACT_PROMPT
    assert "목표주가" in NEWS_IMPACT_PROMPT
    assert "주가 상승·하락 예측이 아님" in NEWS_IMPACT_PROMPT
    assert "확정적으로 단정하지 말고" in NEWS_IMPACT_PROMPT
    assert "외부 데이터" in NEWS_IMPACT_PROMPT


def test_impact_target_uses_only_structured_intent_values() -> None:
    assert impact_target(impact_intent()) == "삼성전자 / 005930 | 메모리 가격"


def test_impact_input_contains_summaries_without_urls() -> None:
    payload = json.loads(build_news_impact_input(impact_intent(), news_summary("A경제")))

    assert payload["target"] == "삼성전자 / 005930 | 메모리 가격"
    assert payload["articles"] == [
        {
            "article_number": 1,
            "title": "기사 1",
            "published_at": "2026-09-16T11:00:00+09:00",
            "publisher": "A경제",
            "summary": "기사 1의 검증된 요약",
        }
    ]


async def test_impact_node_returns_evidence_linked_structured_analysis() -> None:
    summary = news_summary("A경제", "B뉴스")
    model = FakeImpactModel(
        NewsImpactDraft(
            overall_direction="POSITIVE",
            confidence="MEDIUM",
            summary="긍정적 요인이 있으나 실제 영향은 추가 확인이 필요합니다.",
            factors=(positive_factor(1, 2),),
            caveats=("기사 요약만을 근거로 한 분석입니다.",),
        )
    )

    update = await news_impact_node(
        {"news_intent": impact_intent(), "news_summary": summary},
        model=model,
    )

    impact = update["news_impact"]
    assert impact.target == "삼성전자 / 005930 | 메모리 가격"
    assert impact.overall_direction == "POSITIVE"
    assert impact.confidence == "MEDIUM"
    assert impact.factors[0].article_numbers == (1, 2)
    assert len(model.calls) == 1
    assert isinstance(model.calls[0][0], SystemMessage)
    assert isinstance(model.calls[0][1], HumanMessage)


async def test_impact_node_accepts_dictionary_output() -> None:
    model = FakeImpactModel(
        {
            "overall_direction": "UNCERTAIN",
            "confidence": "LOW",
            "summary": "방향을 판단하기 어렵습니다.",
            "factors": [],
            "caveats": ["추가 기사가 필요합니다."],
        }
    )

    update = await news_impact_node(
        {"news_intent": impact_intent(), "news_summary": news_summary("A경제")},
        model=model,
    )

    assert update["news_impact"].overall_direction == "UNCERTAIN"


@pytest.mark.parametrize(
    ("draft", "message"),
    [
        (
            NewsImpactDraft(
                overall_direction="POSITIVE",
                confidence="LOW",
                summary="요약",
                factors=(positive_factor(2),),
                caveats=("주의",),
            ),
            "기사 번호",
        ),
        (
            NewsImpactDraft(
                overall_direction="POSITIVE",
                confidence="LOW",
                summary="요약",
                factors=(positive_factor(1, 1),),
                caveats=("주의",),
            ),
            "중복된 기사 번호",
        ),
        (
            NewsImpactDraft(
                overall_direction="POSITIVE",
                confidence="LOW",
                summary="요약",
                factors=(),
                caveats=("주의",),
            ),
            "하나 이상의 근거",
        ),
        (
            NewsImpactDraft(
                overall_direction="UNCERTAIN",
                confidence="MEDIUM",
                summary="요약",
                factors=(),
                caveats=("주의",),
            ),
            "신뢰도는 LOW",
        ),
    ],
)
async def test_impact_node_rejects_invalid_evidence_contract(
    draft: NewsImpactDraft,
    message: str,
) -> None:
    with pytest.raises(NewsImpactError, match=message):
        await news_impact_node(
            {"news_intent": impact_intent(), "news_summary": news_summary("A경제")},
            model=FakeImpactModel(draft),
        )


async def test_single_publisher_cannot_have_medium_confidence() -> None:
    draft = NewsImpactDraft(
        overall_direction="POSITIVE",
        confidence="MEDIUM",
        summary="요약",
        factors=(positive_factor(1, 2),),
        caveats=("주의",),
    )

    with pytest.raises(NewsImpactError, match="단일 기사 또는 단일 언론사"):
        await news_impact_node(
            {
                "news_intent": impact_intent(),
                "news_summary": news_summary("A경제", "A경제"),
            },
            model=FakeImpactModel(draft),
        )


async def test_empty_summary_returns_uncertain_result_without_model_call() -> None:
    model = FakeImpactModel(error=AssertionError("호출되면 안 됨"))

    update = await news_impact_node(
        {
            "news_intent": impact_intent(),
            "news_summary": NewsSummary(overview="검색 결과 없음", articles=()),
        },
        model=model,
    )

    impact = update["news_impact"]
    assert impact.overall_direction == "UNCERTAIN"
    assert impact.confidence == "LOW"
    assert impact.summary == EMPTY_IMPACT_SUMMARY
    assert impact.factors == ()
    assert model.calls == []


async def test_impact_node_rejects_non_impact_intent_before_model_call() -> None:
    model = FakeImpactModel(error=AssertionError("호출되면 안 됨"))
    intent = NewsIntent(kind="STOCK_NEWS", origin_utterance="삼성전자 뉴스", stock="삼성전자")

    with pytest.raises(NewsImpactError, match="IMPACT_ANALYSIS"):
        await news_impact_node(
            {"news_intent": intent, "news_summary": news_summary("A경제")},
            model=model,
        )

    assert model.calls == []


async def test_impact_node_requires_news_summary() -> None:
    with pytest.raises(NewsImpactError, match="구조화된 뉴스 요약"):
        await news_impact_node({"news_intent": impact_intent()}, model=FakeImpactModel())


async def test_impact_node_wraps_model_failure() -> None:
    model = FakeImpactModel(error=RuntimeError("internal model detail"))

    with pytest.raises(NewsImpactError, match="모델 호출에 실패") as exc_info:
        await news_impact_node(
            {"news_intent": impact_intent(), "news_summary": news_summary("A경제")},
            model=model,
        )

    assert "internal model detail" not in str(exc_info.value)


async def test_created_impact_node_uses_bound_model() -> None:
    model = FakeImpactModel(
        NewsImpactDraft(
            overall_direction="UNCERTAIN",
            confidence="LOW",
            summary="판단하기 어렵습니다.",
            factors=(),
            caveats=("추가 정보가 필요합니다.",),
        )
    )
    node = create_news_impact_node(model)

    update = await node(
        {"news_intent": impact_intent(), "news_summary": news_summary("A경제")}
    )

    assert update["news_impact"].confidence == "LOW"
    assert len(model.calls) == 1
