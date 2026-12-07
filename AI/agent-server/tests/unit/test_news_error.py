"""뉴스 파이프라인 오류를 사용자 응답으로 바꾸는 래퍼 테스트."""

import logging
from datetime import datetime
from typing import Any

import pytest

from app.clients.gms_responses import GMSResponsesError
from app.graph.nodes.news_error import (
    NEWS_ERROR_REPLIES,
    guard_news_entry,
    guard_news_node,
    news_error_code,
)
from app.graph.nodes.news_filter import NewsFilterError
from app.graph.nodes.news_guardrail import (
    render_news_guardrail_reply,
    should_block_news,
)
from app.graph.nodes.news_impact import NewsImpactError
from app.graph.nodes.news_render import news_render_node
from app.graph.nodes.news_search import KOREA_TIMEZONE, NewsSearchQueryError
from app.graph.nodes.news_summary import NewsSummaryError
from app.graph.state import (
    GraphState,
    NewsArticleSummary,
    NewsIntent,
    NewsSummary,
)


def summary_with_article() -> NewsSummary:
    return NewsSummary(
        overview="전체 요약",
        articles=(
            NewsArticleSummary(
                title="차세대 HBM 공개",
                published_at=datetime(2026, 9, 15, 11, 0, tzinfo=KOREA_TIMEZONE),
                publisher="테스트경제",
                url="https://news.example/article/100001",
                summary="신제품을 공개했습니다.",
            ),
        ),
    )


def failing_node(exc: Exception):
    async def node(state: GraphState) -> dict[str, Any]:
        raise exc

    return node


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (NewsFilterError("계약 위반"), "invalid_search_result"),
        (NewsSummaryError("요약 실패"), "summary_failed"),
        (NewsImpactError("영향 분석 실패"), "impact_failed"),
        (NewsSearchQueryError("조건 부족"), "intent_failed"),
        (GMSResponsesError("호출 실패"), "search_failed"),
    ],
)
def test_news_exceptions_map_to_user_facing_codes(exc: Exception, expected: str) -> None:
    assert news_error_code(exc) == expected


def test_intent_validation_error_maps_to_intent_failed() -> None:
    with pytest.raises(Exception) as exc_info:
        NewsIntent.model_validate(
            {"kind": "STOCK_NEWS", "origin_utterance": "뉴스", "limit": 99}
        )

    assert news_error_code(exc_info.value) == "intent_failed"


@pytest.mark.parametrize(
    "exc",
    [TimeoutError("상위 예산 초과"), RuntimeError("예상하지 못한 실패")],
    ids=["timeout", "unexpected"],
)
def test_unmapped_exceptions_are_not_news_errors(exc: Exception) -> None:
    assert news_error_code(exc) is None


async def test_guarded_node_converts_known_failure_to_code(caplog) -> None:
    node = guard_news_node(failing_node(GMSResponsesError("GMS 웹 검색 호출에 실패했습니다.")))

    with caplog.at_level(logging.ERROR):
        update = await node({"news_intent": None})

    assert update == {"news_error": "search_failed"}
    # 사용자 문구와 별개로 원인은 로그에 남아야 한다.
    assert "news node failed" in caplog.text


async def test_guarded_node_reraises_timeout_so_orchestrator_can_handle_it() -> None:
    node = guard_news_node(failing_node(TimeoutError("agent 예산 초과")))

    with pytest.raises(TimeoutError):
        await node({})


async def test_guarded_node_skips_work_after_earlier_failure() -> None:
    calls: list[str] = []

    async def counting_node(state: GraphState) -> dict[str, Any]:
        calls.append("called")
        return {"news_search_query": "실행됨"}

    node = guard_news_node(counting_node)

    update = await node({"news_error": "search_failed"})

    assert update == {}
    assert calls == []


async def test_guarded_node_supports_sync_nodes() -> None:
    def sync_node(state: GraphState) -> dict[str, Any]:
        return {"news_search_query": "동기 노드 결과"}

    node = guard_news_node(sync_node)

    assert await node({}) == {"news_search_query": "동기 노드 결과"}


async def test_entry_node_clears_error_left_from_previous_turn() -> None:
    async def guardrail(state: GraphState) -> dict[str, Any]:
        return {"news_intent": None, "news_missing_slots": ()}

    node = guard_news_entry(guardrail)

    update = await node({"news_error": "search_failed"})

    assert update["news_error"] is None


async def test_entry_node_converts_intent_failure() -> None:
    node = guard_news_entry(failing_node(NewsSearchQueryError("조건 부족")))

    assert await node({}) == {"news_error": "intent_failed"}


async def test_entry_node_reraises_unmapped_failure() -> None:
    node = guard_news_entry(failing_node(RuntimeError("설정 오류")))

    with pytest.raises(RuntimeError):
        await node({})


@pytest.mark.parametrize("code", sorted(NEWS_ERROR_REPLIES))
def test_every_error_code_has_a_guardrail_and_render_reply(code: str) -> None:
    state: GraphState = {"news_error": code}

    assert should_block_news(state) is True
    assert render_news_guardrail_reply(state) == NEWS_ERROR_REPLIES[code]
    assert news_render_node(state)["messages"][0].text == NEWS_ERROR_REPLIES[code]


def test_impact_failure_still_shows_collected_articles() -> None:
    state: GraphState = {
        "news_error": "impact_failed",
        "news_intent": NewsIntent(
            kind="IMPACT_ANALYSIS",
            origin_utterance="영향 알려줘",
            stock="삼성전자",
        ),
        "news_summary": summary_with_article(),
    }

    reply = news_render_node(state)["messages"][0].text

    assert reply.startswith("뉴스 영향 분석을 만들지 못했습니다. 검색된 기사만 보여드립니다.")
    assert "1. 차세대 HBM 공개" in reply
    assert "   - 출처: 테스트경제 · 2026-09-15 11:00 KST" in reply
    assert "**영향 분석" not in reply


def test_summary_failure_does_not_show_stale_articles() -> None:
    state: GraphState = {
        "news_error": "summary_failed",
        "news_summary": summary_with_article(),
    }

    reply = news_render_node(state)["messages"][0].text

    assert reply == NEWS_ERROR_REPLIES["summary_failed"]
    assert "차세대 HBM 공개" not in reply
