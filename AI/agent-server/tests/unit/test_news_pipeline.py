"""검색부터 최종 응답까지 뉴스 노드 체인의 Mock 기반 통합 테스트.

노드 단위 테스트가 잡지 못하는 노드 간 계약(필터 출력 → 요약 입력, 요약 기사 번호 →
영향 분석 근거 → 렌더 번호)을 검증한다. 실제 GMS와 LLM은 호출하지 않는다.
"""

import json
from datetime import datetime
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from app.clients.gms_responses import (
    GMSResponsesError,
    TokenUsage,
    WebSearchResult,
    WebSource,
)
from app.graph.nodes.news_filter import NewsFilterError, news_filter_node
from app.graph.nodes.news_impact import NewsImpactDraft, news_impact_node
from app.graph.nodes.news_render import news_render_node
from app.graph.nodes.news_search import KOREA_TIMEZONE, news_search_node
from app.graph.nodes.news_summary import (
    EMPTY_NEWS_SUMMARY,
    ArticleSummaryDraft,
    NewsSummaryDraft,
    news_summary_node,
)
from app.graph.state import GraphState, NewsIntent

NOW = datetime(2026, 9, 16, 12, 0, tzinfo=KOREA_TIMEZONE)

FIRST_URL = "https://news.example/article/100001"
SECOND_URL = "https://news.example/articles/200002"
HUB_URL = "https://news.example/news"
UNCITED_URL = "https://news.example/article/300003"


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
        "summary": f"{title} 검색 요약",
    }


def search_result(payload: object, *urls: str) -> WebSearchResult:
    """GMS가 반환한 본문과 인용 출처를 흉내 낸다."""
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return WebSearchResult(
        response_id="resp_pipeline",
        model="gpt-5.4-mini",
        text=text,
        sources=tuple(WebSource(title=None, url=url) for url in urls),
        search_call_count=1,
        usage=TokenUsage(input_tokens=400, output_tokens=266, total_tokens=666),
    )


class FakeSearchClient:
    def __init__(self, result: WebSearchResult | None = None, error: Exception | None = None):
        self.result = result
        self.error = error
        self.queries: list[str] = []

    async def web_search(self, query: str) -> WebSearchResult:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


class EchoSummaryModel:
    """요약 모델에 전달된 기사 번호를 그대로 사용해 구조화 출력을 만든다."""

    def __init__(self) -> None:
        self.inputs: list[list[dict[str, Any]]] = []

    async def ainvoke(self, messages: list[Any]) -> NewsSummaryDraft:
        payload = json.loads(messages[1].content)
        self.inputs.append(payload["articles"])
        return NewsSummaryDraft(
            overview="검증된 기사 전체 요약",
            articles=tuple(
                ArticleSummaryDraft(
                    article_number=item["article_number"],
                    summary=f"{item['title']} 본문 요약",
                )
                for item in payload["articles"]
            ),
        )


class EchoImpactModel:
    """입력으로 받은 모든 기사 번호를 근거로 연결한 영향 분석을 만든다."""

    def __init__(self) -> None:
        self.inputs: list[dict[str, Any]] = []

    async def ainvoke(self, messages: list[Any]) -> NewsImpactDraft:
        payload = json.loads(messages[1].content)
        self.inputs.append(payload)
        numbers = tuple(item["article_number"] for item in payload["articles"])
        return NewsImpactDraft(
            overall_direction="POSITIVE",
            confidence="LOW",
            summary="기사에서 확인된 사실만으로 정리한 잠재 영향입니다.",
            factors=(
                {
                    "factor": "신제품 공개",
                    "direction": "POSITIVE",
                    "horizon": "SHORT_TERM",
                    "rationale": "기사에서 공개 일정을 확인했습니다.",
                    "article_numbers": numbers,
                },
            ),
            caveats=("실제 실적 영향은 확인되지 않았습니다.",),
        )


class ForbiddenModel:
    def __init__(self) -> None:
        self.calls = 0

    async def ainvoke(self, messages: list[Any]) -> Any:
        self.calls += 1
        raise AssertionError("검증된 기사가 없으면 모델을 호출하면 안 된다")


async def run_news_pipeline(
    state: GraphState,
    *,
    client: FakeSearchClient,
    summary_model: Any,
    impact_model: Any = None,
    current_time: datetime = NOW,
) -> GraphState:
    """그래프 연결 전까지 계획된 노드 순서를 그대로 이어 실행한다."""
    state = dict(state)
    state.update(
        await news_search_node(
            state,
            client=client,
            current_date_provider=lambda: current_time.date(),
        )
    )
    state.update(news_filter_node(state, current_time_provider=lambda: current_time))
    state.update(await news_summary_node(state, model=summary_model))
    if state["news_intent"].kind == "IMPACT_ANALYSIS":
        state.update(await news_impact_node(state, model=impact_model))
    state.update(news_render_node(state))
    return state


def rendered_text(state: GraphState) -> str:
    message = state["messages"][0]
    assert isinstance(message, AIMessage)
    return message.text


def stock_intent(**overrides: Any) -> NewsIntent:
    values: dict[str, Any] = {
        "kind": "STOCK_NEWS",
        "origin_utterance": "삼성전자 뉴스 알려줘",
        "stock": "삼성전자",
        "symbol": "005930",
    }
    values.update(overrides)
    return NewsIntent(**values)


async def test_search_to_render_keeps_only_verified_articles_with_sources() -> None:
    payload = {
        "articles": [
            article(
                "차세대 HBM 공개",
                "2026-09-16T11:00:00+09:00",
                f"{FIRST_URL}?utm_source=openai",
            ),
            article("해외 공급 계약", "2026-09-16T09:00:00+09:00", SECOND_URL),
            article("반도체 뉴스 모음", "2026-09-16T10:00:00+09:00", HUB_URL),
            article("인용되지 않은 기사", "2026-09-16T10:30:00+09:00", UNCITED_URL),
        ]
    }
    client = FakeSearchClient(search_result(payload, FIRST_URL, SECOND_URL, HUB_URL))
    summary_model = EchoSummaryModel()

    state = await run_news_pipeline(
        {"news_intent": stock_intent()},
        client=client,
        summary_model=summary_model,
    )

    # 검색은 한 번만 실행하고 Intent 조건이 쿼리에 반영돼야 한다.
    assert len(client.queries) == 1
    assert "삼성전자" in client.queries[0]

    stats = state["news_filter_stats"]
    assert stats.candidate_count == 4
    assert stats.accepted_count == 2
    assert stats.rejected == {"non_article_url": 1, "uncited_url": 1}

    # 요약 모델에는 검증을 통과한 기사만 번호와 함께 전달된다.
    assert [item["article_number"] for item in summary_model.inputs[0]] == [1, 2]
    assert [item["title"] for item in summary_model.inputs[0]] == [
        "차세대 HBM 공개",
        "해외 공급 계약",
    ]

    content = rendered_text(state)
    assert content.splitlines() == [
        "검증된 기사 전체 요약",
        "",
        "1. 차세대 HBM 공개",
        "   - 차세대 HBM 공개 본문 요약",
        "   - 출처: 테스트경제 · 2026-09-16 11:00 KST",
        f"   - 원문: {FIRST_URL}",
        "",
        "2. 해외 공급 계약",
        "   - 해외 공급 계약 본문 요약",
        "   - 출처: 테스트경제 · 2026-09-16 09:00 KST",
        f"   - 원문: {SECOND_URL}",
    ]
    assert HUB_URL not in content
    assert UNCITED_URL not in content


async def test_impact_branch_links_factors_to_rendered_article_numbers() -> None:
    payload = {
        "articles": [
            article("차세대 HBM 공개", "2026-09-16T11:00:00+09:00", FIRST_URL),
            article(
                "해외 공급 계약",
                "2026-09-16T09:00:00+09:00",
                SECOND_URL,
                publisher="다른경제",
            ),
        ]
    }
    client = FakeSearchClient(search_result(payload, FIRST_URL, SECOND_URL))
    impact_model = EchoImpactModel()

    state = await run_news_pipeline(
        {"news_intent": stock_intent(kind="IMPACT_ANALYSIS")},
        client=client,
        summary_model=EchoSummaryModel(),
        impact_model=impact_model,
    )

    # 영향 분석 입력의 기사 번호는 요약 단계 번호를 그대로 이어받는다.
    assert [item["article_number"] for item in impact_model.inputs[0]["articles"]] == [1, 2]
    assert impact_model.inputs[0]["target"] == "삼성전자 / 005930"

    content = rendered_text(state)
    assert "1. 차세대 HBM 공개" in content
    assert "2. 해외 공급 계약" in content
    assert "**영향 분석: 삼성전자 / 005930**" in content
    assert "   - 근거 기사: 1번 「차세대 HBM 공개」, 2번 「해외 공급 계약」" in content


async def test_empty_search_result_skips_models_and_explains() -> None:
    client = FakeSearchClient(search_result({"articles": []}))
    summary_model = ForbiddenModel()
    impact_model = ForbiddenModel()

    state = await run_news_pipeline(
        {"news_intent": stock_intent(kind="IMPACT_ANALYSIS")},
        client=client,
        summary_model=summary_model,
        impact_model=impact_model,
    )

    assert summary_model.calls == 0
    assert impact_model.calls == 0
    content = rendered_text(state)
    assert content.startswith(EMPTY_NEWS_SUMMARY)
    assert "검증된 뉴스가 없어" in content


async def test_all_candidates_rejected_reports_no_verified_article() -> None:
    payload = {"articles": [article("뉴스 모음", "2026-09-16T10:00:00+09:00", HUB_URL)]}
    client = FakeSearchClient(search_result(payload, HUB_URL))
    summary_model = ForbiddenModel()

    state = await run_news_pipeline(
        {"news_intent": stock_intent()},
        client=client,
        summary_model=summary_model,
    )

    assert state["news_filter_stats"].rejected == {"non_article_url": 1}
    assert summary_model.calls == 0
    assert rendered_text(state) == EMPTY_NEWS_SUMMARY


async def test_gms_failure_stops_pipeline_before_summary_model() -> None:
    client = FakeSearchClient(error=GMSResponsesError("GMS 웹 검색 호출에 실패했습니다."))
    summary_model = ForbiddenModel()

    with pytest.raises(GMSResponsesError):
        await run_news_pipeline(
            {"news_intent": stock_intent()},
            client=client,
            summary_model=summary_model,
        )

    assert summary_model.calls == 0


@pytest.mark.parametrize(
    "text",
    ["웹 검색 결과를 찾지 못했습니다.", '{"results": []}'],
    ids=["not-json", "missing-articles"],
)
async def test_non_contract_search_response_raises_filter_error(text: str) -> None:
    client = FakeSearchClient(search_result(text, FIRST_URL))
    summary_model = ForbiddenModel()

    with pytest.raises(NewsFilterError):
        await run_news_pipeline(
            {"news_intent": stock_intent()},
            client=client,
            summary_model=summary_model,
        )

    assert summary_model.calls == 0


async def test_duplicate_articles_are_numbered_once() -> None:
    payload = {
        "articles": [
            article("차세대 HBM 공개", "2026-09-16T11:00:00+09:00", FIRST_URL),
            article("차세대 HBM 공개", "2026-09-16T10:00:00+09:00", SECOND_URL),
        ]
    }
    client = FakeSearchClient(search_result(payload, FIRST_URL, SECOND_URL))
    summary_model = EchoSummaryModel()

    state = await run_news_pipeline(
        {"news_intent": stock_intent()},
        client=client,
        summary_model=summary_model,
    )

    assert state["news_filter_stats"].rejected == {"duplicate": 1}
    assert len(summary_model.inputs[0]) == 1
    content = rendered_text(state)
    assert "1. 차세대 HBM 공개" in content
    assert "2." not in content


async def test_previous_turn_impact_is_not_reused_in_next_news_turn() -> None:
    impact_payload = {
        "articles": [
            article("차세대 HBM 공개", "2026-09-16T11:00:00+09:00", FIRST_URL),
            article(
                "해외 공급 계약",
                "2026-09-16T09:00:00+09:00",
                SECOND_URL,
                publisher="다른경제",
            ),
        ]
    }
    first_turn = await run_news_pipeline(
        {"news_intent": stock_intent(kind="IMPACT_ANALYSIS")},
        client=FakeSearchClient(search_result(impact_payload, FIRST_URL, SECOND_URL)),
        summary_model=EchoSummaryModel(),
        impact_model=EchoImpactModel(),
    )
    assert "**영향 분석" in rendered_text(first_turn)

    # 체크포인트에 남은 news_impact를 그대로 둔 채 다음 턴을 실행한다.
    follow_up_payload = {
        "articles": [article("신규 기사", "2026-09-16T11:30:00+09:00", FIRST_URL)]
    }
    second_turn = await run_news_pipeline(
        {**first_turn, "news_intent": stock_intent(origin_utterance="다른 뉴스 더 알려줘")},
        client=FakeSearchClient(search_result(follow_up_payload, FIRST_URL)),
        summary_model=EchoSummaryModel(),
    )

    assert second_turn["news_impact"] is first_turn["news_impact"]
    content = rendered_text(second_turn)
    assert "영향 분석" not in content
    assert "1. 신규 기사" in content
