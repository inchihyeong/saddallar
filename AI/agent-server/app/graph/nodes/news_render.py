"""검증된 뉴스 요약과 영향 분석을 결정적 Markdown 응답으로 렌더링."""

from collections.abc import Sequence
from datetime import datetime

from langchain_core.messages import AIMessage

from app.graph.nodes.news_error import NEWS_ERROR_REPLIES
from app.graph.nodes.news_search import KOREA_TIMEZONE
from app.graph.nodes.reply_source import fixed_reply
from app.graph.state import (
    GraphState,
    NewsArticleSummary,
    NewsImpactAnalysis,
    NewsImpactConfidence,
    NewsImpactDirection,
    NewsImpactFactor,
    NewsImpactHorizon,
    NewsSummary,
)

IMPACT_DIRECTION_LABELS: dict[NewsImpactDirection, str] = {
    "POSITIVE": "긍정적",
    "NEGATIVE": "부정적",
    "MIXED": "혼재",
    "NEUTRAL": "중립적",
    "UNCERTAIN": "판단 어려움",
}
IMPACT_CONFIDENCE_LABELS: dict[NewsImpactConfidence, str] = {
    "LOW": "낮음",
    "MEDIUM": "보통",
}
IMPACT_HORIZON_LABELS: dict[NewsImpactHorizon, str] = {
    "SHORT_TERM": "단기",
    "MEDIUM_TERM": "중기",
    "UNSPECIFIED": "기간 불명",
}


class NewsRenderError(ValueError):
    """최종 응답 렌더링에 필요한 뉴스 결과가 없음."""


def format_published_at(published_at: datetime) -> str:
    """발행 시각을 한국 시간대 기준 표기로 변환한다."""
    return published_at.astimezone(KOREA_TIMEZONE).strftime("%Y-%m-%d %H:%M KST")


def _single_line(value: str) -> str:
    """검색 결과 문자열의 줄바꿈을 제거해 목록 구조가 깨지지 않게 한다."""
    return " ".join(value.split())


def _article_lines(number: int, article: NewsArticleSummary) -> list[str]:
    source = f"{_single_line(article.publisher)} · {format_published_at(article.published_at)}"
    return [
        f"{number}. {_single_line(article.title)}",
        f"   - {_single_line(article.summary)}",
        f"   - 출처: {source}",
        f"   - 원문: {article.url}",
    ]


def render_news_summary(summary: NewsSummary) -> str:
    """전체 요약과 번호가 매겨진 기사 목록을 Markdown으로 만든다."""
    lines = [_single_line(summary.overview)]
    for number, article in enumerate(summary.articles, start=1):
        lines.append("")
        lines.extend(_article_lines(number, article))
    return "\n".join(lines)


def _evidence_label(
    factor: NewsImpactFactor,
    articles: Sequence[NewsArticleSummary],
) -> str:
    """영향 요인의 기사 번호를 실제 기사 제목과 연결한다."""
    # 제목에 쉼표가 흔해 구분자와 섞이지 않도록 낫표로 감싼다.
    return ", ".join(
        f"{number}번 「{_single_line(articles[number - 1].title)}」"
        for number in factor.article_numbers
    )


def render_news_impact(
    impact: NewsImpactAnalysis,
    articles: Sequence[NewsArticleSummary],
) -> str:
    """영향 분석 결과를 근거 기사와 함께 Markdown으로 만든다."""
    lines = [
        f"**영향 분석: {_single_line(impact.target)}**",
        "",
        f"- 전반적 방향: {IMPACT_DIRECTION_LABELS[impact.overall_direction]}",
        f"- 신뢰도: {IMPACT_CONFIDENCE_LABELS[impact.confidence]}",
        "",
        _single_line(impact.summary),
    ]

    if impact.factors:
        lines.extend(["", "**영향 요인**"])
        for number, factor in enumerate(impact.factors, start=1):
            direction = IMPACT_DIRECTION_LABELS[factor.direction]
            horizon = IMPACT_HORIZON_LABELS[factor.horizon]
            lines.extend(
                [
                    "",
                    f"{number}. {_single_line(factor.factor)} ({direction} · {horizon})",
                    f"   - 근거: {_single_line(factor.rationale)}",
                    f"   - 근거 기사: {_evidence_label(factor, articles)}",
                ]
            )

    lines.extend(["", "**유의사항**", ""])
    lines.extend(f"- {_single_line(caveat)}" for caveat in impact.caveats)
    return "\n".join(lines)


def news_render_node(state: GraphState) -> dict[str, list[AIMessage]]:
    """검증된 뉴스 결과를 LLM 재호출 없이 결정적 응답으로 만든다."""
    summary = state.get("news_summary")
    error = state.get("news_error")
    if error is not None:
        # 요약까지 끝낸 뒤 영향 분석만 실패했다면 확보한 기사는 그대로 전달한다.
        if error == "impact_failed" and summary is not None:
            reply = (
                f"{NEWS_ERROR_REPLIES[error]} 검색된 기사만 보여드립니다."
                f"\n\n{render_news_summary(summary)}"
            )
            return {"messages": [AIMessage(content=reply)]}
        return {"messages": [fixed_reply(NEWS_ERROR_REPLIES[error])]}

    if summary is None:
        raise NewsRenderError("뉴스 응답 렌더링에는 구조화된 뉴스 요약이 필요합니다.")

    sections = [render_news_summary(summary)]
    intent = state.get("news_intent")
    impact = state.get("news_impact")
    # 이전 턴의 영향 분석이 남아 있어도 이번 요청이 영향 분석일 때만 결합한다.
    if impact is not None and intent is not None and intent.kind == "IMPACT_ANALYSIS":
        sections.append(render_news_impact(impact, summary.articles))
    return {"messages": [AIMessage(content="\n\n".join(sections))]}
