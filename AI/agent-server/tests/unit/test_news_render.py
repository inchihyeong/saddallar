"""출처·발행 시각 표시와 영향 분석 근거 연결 렌더링 테스트."""

from datetime import UTC, datetime

import pytest

from app.graph.nodes.news_render import (
    NewsRenderError,
    format_published_at,
    news_render_node,
    render_news_impact,
    render_news_summary,
)
from app.graph.nodes.news_search import KOREA_TIMEZONE
from app.graph.nodes.news_summary import EMPTY_NEWS_SUMMARY
from app.graph.state import (
    NewsArticleSummary,
    NewsImpactAnalysis,
    NewsImpactFactor,
    NewsIntent,
    NewsIntentKind,
    NewsSummary,
)


def article_summary(
    title: str,
    url: str,
    *,
    hour: int,
    summary: str = "기사 요약",
    publisher: str = "테스트경제",
) -> NewsArticleSummary:
    return NewsArticleSummary(
        title=title,
        published_at=datetime(2026, 9, 16, hour, 0, tzinfo=KOREA_TIMEZONE),
        publisher=publisher,
        url=url,
        summary=summary,
    )


def two_article_summary() -> NewsSummary:
    return NewsSummary(
        overview="전체 요약",
        articles=(
            article_summary(
                "첫 번째 기사",
                "https://news.example/article/100001",
                hour=11,
                summary="첫 번째 요약",
            ),
            article_summary(
                "두 번째 기사",
                "https://news.example/article/200002",
                hour=10,
                summary="두 번째 요약",
            ),
        ),
    )


def news_intent(kind: NewsIntentKind) -> NewsIntent:
    return NewsIntent(kind=kind, origin_utterance="삼성전자 뉴스 알려줘", stock="삼성전자")


def impact_analysis(**overrides: object) -> NewsImpactAnalysis:
    values: dict[str, object] = {
        "target": "삼성전자",
        "overall_direction": "POSITIVE",
        "confidence": "LOW",
        "summary": "신제품 공개가 사업에 미칠 수 있는 영향입니다.",
        "factors": (
            NewsImpactFactor(
                factor="신제품 출시",
                direction="POSITIVE",
                horizon="SHORT_TERM",
                rationale="기사에서 신제품 공개 일정을 확인했습니다.",
                article_numbers=(1, 2),
            ),
        ),
        "caveats": ("실제 매출 영향은 아직 확인되지 않았습니다.",),
    }
    values.update(overrides)
    return NewsImpactAnalysis(**values)


def test_published_at_is_displayed_in_korea_time() -> None:
    published_at = datetime(2026, 9, 16, 1, 30, tzinfo=UTC)

    assert format_published_at(published_at) == "2026-09-16 10:30 KST"


def test_summary_renders_numbered_articles_with_source_and_time() -> None:
    rendered = render_news_summary(two_article_summary())

    assert rendered == (
        "전체 요약\n"
        "\n"
        "1. 첫 번째 기사\n"
        "   - 첫 번째 요약\n"
        "   - 출처: 테스트경제 · 2026-09-16 11:00 KST\n"
        "   - 원문: https://news.example/article/100001\n"
        "\n"
        "2. 두 번째 기사\n"
        "   - 두 번째 요약\n"
        "   - 출처: 테스트경제 · 2026-09-16 10:00 KST\n"
        "   - 원문: https://news.example/article/200002"
    )


def test_multiline_search_values_do_not_break_list_structure() -> None:
    summary = NewsSummary(
        overview="전체\n요약",
        articles=(
            article_summary(
                "제목\n줄바꿈",
                "https://news.example/article/100001",
                hour=10,
                summary="요약\n줄바꿈",
            ),
        ),
    )

    rendered = render_news_summary(summary)

    assert rendered.splitlines() == [
        "전체 요약",
        "",
        "1. 제목 줄바꿈",
        "   - 요약 줄바꿈",
        "   - 출처: 테스트경제 · 2026-09-16 10:00 KST",
        "   - 원문: https://news.example/article/100001",
    ]


def test_empty_articles_render_overview_only() -> None:
    summary = NewsSummary(overview=EMPTY_NEWS_SUMMARY, articles=())

    assert render_news_summary(summary) == EMPTY_NEWS_SUMMARY


def test_impact_links_article_numbers_to_titles() -> None:
    summary = two_article_summary()

    rendered = render_news_impact(impact_analysis(), summary.articles)

    assert "**영향 분석: 삼성전자**" in rendered
    assert "- 전반적 방향: 긍정적" in rendered
    assert "- 신뢰도: 낮음" in rendered
    assert "1. 신제품 출시 (긍정적 · 단기)" in rendered
    assert "   - 근거 기사: 1번 「첫 번째 기사」, 2번 「두 번째 기사」" in rendered
    assert "- 실제 매출 영향은 아직 확인되지 않았습니다." in rendered


def test_impact_without_factors_keeps_caveats() -> None:
    impact = impact_analysis(
        overall_direction="UNCERTAIN",
        factors=(),
        caveats=("근거 기사가 부족합니다.",),
    )

    rendered = render_news_impact(impact, ())

    assert "**영향 요인**" not in rendered
    assert "- 전반적 방향: 판단 어려움" in rendered
    assert rendered.endswith("- 근거 기사가 부족합니다.")


def test_node_combines_summary_and_impact_for_impact_intent() -> None:
    state = {
        "news_intent": news_intent("IMPACT_ANALYSIS"),
        "news_summary": two_article_summary(),
        "news_impact": impact_analysis(),
    }

    update = news_render_node(state)

    content = update["messages"][0].content
    assert content.startswith("전체 요약")
    assert "**영향 분석: 삼성전자**" in content


def test_node_omits_impact_left_from_previous_turn() -> None:
    state = {
        "news_intent": news_intent("STOCK_NEWS"),
        "news_summary": two_article_summary(),
        "news_impact": impact_analysis(),
    }

    content = news_render_node(state)["messages"][0].content

    assert "영향 분석" not in content


def test_node_requires_news_summary() -> None:
    with pytest.raises(NewsRenderError, match="뉴스 요약"):
        news_render_node({})
