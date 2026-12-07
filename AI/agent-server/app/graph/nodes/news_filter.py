"""뉴스 검색 후보의 날짜·개별 기사·중복·정렬 검증."""

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.graph.nodes.news_search import KOREA_TIMEZONE
from app.graph.state import (
    GraphState,
    NewsArticle,
    NewsFilterStats,
    NewsIntent,
)

TRACKING_QUERY_KEYS = frozenset(
    {
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "ref",
        "source",
    }
)
ARTICLE_ID_QUERY_KEYS = frozenset(
    {"aid", "article_id", "articleid", "idx", "news_id", "newsid", "no", "oid"}
)
ARTICLE_PATH_MARKERS = frozenset(
    {"article", "articles", "read", "story", "stories", "view"}
)
HUB_PATH_NAMES = frozenset(
    {
        "category",
        "home",
        "latest",
        "list",
        "main",
        "market",
        "markets",
        "money",
        "news",
        "search",
        "section",
        "stock",
        "stocks",
    }
)


class NewsFilterError(ValueError):
    """검색 결과를 기사 후보 계약으로 해석할 수 없음."""


class NewsArticleCandidate(BaseModel):
    """GMS 검색 응답에서 추출한 검증 전 기사 후보."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1)
    published_at: datetime
    publisher: str = Field(min_length=1)
    url: str = Field(min_length=1)
    summary: str | None = Field(default=None, min_length=1)

    @field_validator("published_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("published_at에는 시간대가 필요합니다.")
        return value


def korea_now() -> datetime:
    """서버 시간대와 무관한 한국 기준 현재 시각."""
    return datetime.now(KOREA_TIMEZONE)


def canonicalize_url(url: str) -> str | None:
    """추적 파라미터와 fragment를 제거해 비교 가능한 HTTP(S) URL로 만든다."""
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None

    host = parsed.hostname.lower()
    if port is not None:
        host = f"{host}:{port}"
    path = re.sub(r"/{2,}", "/", parsed.path).rstrip("/") or "/"
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in TRACKING_QUERY_KEYS
    ]
    query.sort()
    return urlunsplit((parsed.scheme.lower(), host, path, urlencode(query), ""))


def is_individual_article_url(url: str) -> bool:
    """URL 구조에 기사 식별자가 있고 목록·홈 경로가 아닌지 확인한다."""
    canonical = canonicalize_url(url)
    if canonical is None:
        return False
    parsed = urlsplit(canonical)
    segments = [segment.casefold() for segment in parsed.path.split("/") if segment]
    query_keys = {key.casefold() for key, _ in parse_qsl(parsed.query)}
    if not segments:
        return False
    if query_keys & ARTICLE_ID_QUERY_KEYS:
        return True

    last_segment = segments[-1].split(".", 1)[0]
    if last_segment in HUB_PATH_NAMES:
        return False
    if re.search(r"\d{5,}", last_segment):
        return True
    if any(
        marker in segments and segments.index(marker) < len(segments) - 1
        for marker in ARTICLE_PATH_MARKERS
    ):
        return True
    return len(last_segment) >= 24 and last_segment.count("-") >= 2


def _normalize_title(title: str) -> str:
    normalized = unicodedata.normalize("NFKC", title).casefold()
    return re.sub(r"[^0-9a-z가-힣]", "", normalized)


def _json_payload(text: str) -> Mapping[str, Any]:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped, count=1, flags=re.IGNORECASE)
        stripped = re.sub(r"\s*```$", "", stripped, count=1)
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise NewsFilterError("뉴스 검색 응답이 유효한 JSON이 아닙니다.") from exc
    if not isinstance(payload, Mapping):
        raise NewsFilterError("뉴스 검색 응답은 JSON 객체여야 합니다.")
    return payload


def _raw_candidates(text: str) -> list[Any]:
    payload = _json_payload(text)
    articles = payload.get("articles")
    if not isinstance(articles, list):
        raise NewsFilterError("뉴스 검색 응답에 articles 배열이 필요합니다.")
    return articles


def _is_in_period(candidate: NewsArticleCandidate, intent: NewsIntent) -> bool:
    published_date = candidate.published_at.astimezone(KOREA_TIMEZONE).date()
    if intent.date_from is not None and published_date < intent.date_from:
        return False
    return not (intent.date_to is not None and published_date > intent.date_to)


def _cited_urls(state: GraphState) -> set[str]:
    result = state["news_search_result"]
    return {
        canonical
        for source in result.sources
        if (canonical := canonicalize_url(source.url)) is not None
    }


def filter_news_articles(
    *,
    intent: NewsIntent,
    search_text: str,
    cited_urls: set[str],
    current_time: datetime,
) -> tuple[tuple[NewsArticle, ...], NewsFilterStats]:
    """검색 후보를 검증하고 Intent 정렬 기준과 개수 제한을 적용한다."""
    if current_time.tzinfo is None or current_time.utcoffset() is None:
        raise ValueError("current_time에는 시간대가 필요합니다.")

    raw_candidates = _raw_candidates(search_text)
    rejected: Counter[str] = Counter()
    accepted: list[tuple[int, NewsArticle]] = []
    future_boundary = current_time.astimezone(KOREA_TIMEZONE) + timedelta(minutes=5)

    for index, raw_candidate in enumerate(raw_candidates):
        try:
            candidate = NewsArticleCandidate.model_validate(raw_candidate)
        except ValidationError:
            rejected["invalid_metadata"] += 1
            continue

        published_at = candidate.published_at.astimezone(KOREA_TIMEZONE)
        if published_at > future_boundary:
            rejected["future_date"] += 1
            continue
        if not _is_in_period(candidate, intent):
            rejected["outside_period"] += 1
            continue

        canonical_url = canonicalize_url(candidate.url)
        if canonical_url is None or not is_individual_article_url(canonical_url):
            rejected["non_article_url"] += 1
            continue
        if canonical_url not in cited_urls:
            rejected["uncited_url"] += 1
            continue

        accepted.append(
            (
                index,
                NewsArticle(
                    title=candidate.title,
                    published_at=published_at,
                    publisher=candidate.publisher,
                    url=canonical_url,
                    summary=candidate.summary,
                ),
            )
        )

    if intent.sort == "LATEST":
        accepted.sort(key=lambda item: (-item[1].published_at.timestamp(), item[0]))

    deduplicated: list[NewsArticle] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for _, article in accepted:
        normalized_title = _normalize_title(article.title)
        if article.url in seen_urls or normalized_title in seen_titles:
            rejected["duplicate"] += 1
            continue
        seen_urls.add(article.url)
        seen_titles.add(normalized_title)
        deduplicated.append(article)

    if len(deduplicated) > intent.limit:
        rejected["limit_exceeded"] += len(deduplicated) - intent.limit
    articles = tuple(deduplicated[: intent.limit])
    stats = NewsFilterStats(
        candidate_count=len(raw_candidates),
        accepted_count=len(articles),
        rejected=dict(sorted(rejected.items())),
    )
    return articles, stats


def news_filter_node(
    state: GraphState,
    *,
    current_time_provider: Callable[[], datetime] = korea_now,
) -> dict[str, tuple[NewsArticle, ...] | NewsFilterStats]:
    """State의 검색 결과를 검증된 개별 기사 목록으로 변환한다."""
    intent = state.get("news_intent")
    search_result = state.get("news_search_result")
    if intent is None or search_result is None:
        raise NewsFilterError("뉴스 필터링에는 Intent와 검색 결과가 필요합니다.")

    articles, stats = filter_news_articles(
        intent=intent,
        search_text=search_result.text,
        cited_urls=_cited_urls(state),
        current_time=current_time_provider(),
    )
    return {
        "news_articles": articles,
        "news_filter_stats": stats,
    }
