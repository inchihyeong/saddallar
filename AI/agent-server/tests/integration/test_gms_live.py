"""실제 GMS를 호출해 뉴스 파이프라인 계약을 검증한다.

실행할 때마다 토큰을 소모하므로 기본 실행에서는 건너뛴다. CI(`uv run pytest`)도
tests 전체를 돌리므로 RUN_GMS_LIVE와 GMS_API_KEY가 모두 있을 때만 실행되게 이중으로 막는다.

    RUN_GMS_LIVE=1 uv run pytest tests/integration/test_gms_live.py -v -s

비용을 줄이기 위해 검색은 기사 2건, max_tool_calls=1로 제한한다. 모델은 운영과 동일하게
둔다. web_search 호출 자체가 LLM_MODEL_AGENT를 쓰므로 모델을 바꾸면 검증 대상이 달라진다.
"""

import json
import os
import time

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError

from app.clients.gms_responses import GMSResponsesClient, WebSearchOptions
from app.clients.llm import get_llm
from app.config import get_settings
from app.graph.builder import build_graph
from app.graph.nodes.agent import finance_education_agent_node
from app.graph.nodes.final_guardrail import judge_reply, verdict_violation
from app.graph.nodes.news_filter import (
    NewsArticleCandidate,
    canonicalize_url,
    filter_news_articles,
    korea_now,
)
from app.graph.nodes.news_guardrail import news_guardrail_node
from app.graph.nodes.news_search import build_news_search_query
from app.graph.nodes.router import route_node
from app.graph.nodes.scope import UNSUPPORTED_REPLY
from app.graph.state import NewsIntent, RequestContext

# GMS_API_KEY는 .env로 들어오므로 os.environ이 아니라 Settings에서 확인한다.
pytestmark = pytest.mark.skipif(
    not (os.getenv("RUN_GMS_LIVE") == "1" and get_settings().gms_api_key),
    reason="실제 GMS 호출 검증은 RUN_GMS_LIVE=1과 GMS_API_KEY가 모두 있을 때만 실행합니다.",
)

LIVE_OPTIONS = WebSearchOptions(search_context_size="low", max_tool_calls=1)


def stock_news_intent() -> NewsIntent:
    return NewsIntent(
        kind="STOCK_NEWS",
        origin_utterance="삼성전자 뉴스 알려줘",
        stock="삼성전자",
        symbol="005930",
        limit=2,
    )


def request_context() -> RequestContext:
    return RequestContext(user_id="live-check", env="demo", trace_id="trace-gms-live")


def _report_candidate_errors(search_text: str) -> None:
    """기사가 모두 탈락했을 때 후보별 검증 실패 원인을 그대로 보여준다."""
    try:
        payload = json.loads(search_text.strip().removeprefix("```json").removesuffix("```"))
    except json.JSONDecodeError as exc:
        print(f"[후보 진단] JSON 파싱 실패: {exc}")
        return

    for index, raw in enumerate(payload.get("articles", []), start=1):
        print(f"[후보 {index}] {raw}")
        try:
            NewsArticleCandidate.model_validate(raw)
        except ValidationError as exc:
            for error in exc.errors():
                print(f"  실패: {error['loc']} {error['type']} - {error['msg']}")


async def test_gms_proxy_and_credentials_resolve() -> None:
    """web_search 없이 최소 호출로 주소 정규화와 인증만 확인한다."""
    settings = get_settings()
    model = get_llm(settings.llm_model_utility)

    response = await model.ainvoke([HumanMessage(content="한 단어로 답하세요: 확인")])

    assert response.text.strip()
    print(f"\n[연결 확인] utility model={settings.llm_model_utility} 응답 수신")


async def test_web_search_result_satisfies_article_contract() -> None:
    """실제 검색 응답이 JSON 계약과 개별 기사 URL 검증을 통과하는지 본다."""
    intent = stock_news_intent()
    query = build_news_search_query(intent)
    client = GMSResponsesClient()

    started = time.perf_counter()
    result = await client.web_search(query, options=LIVE_OPTIONS)
    elapsed = time.perf_counter() - started

    print(
        f"\n[검색] {elapsed:.2f}s, 검색 호출 {result.search_call_count}회, "
        f"토큰 in={result.usage.input_tokens} out={result.usage.output_tokens} "
        f"total={result.usage.total_tokens}, 출처 {len(result.sources)}건"
    )
    print(f"[응답 본문]\n{result.text}")

    cited = {source.url for source in result.sources}
    articles, stats = filter_news_articles(
        intent=intent,
        search_text=result.text,
        cited_urls={
            url
            for source in result.sources
            if (url := canonicalize_url(source.url)) is not None
        },
        current_time=korea_now(),
    )
    print(
        f"[필터] 후보 {stats.candidate_count}건 → 통과 {stats.accepted_count}건, "
        f"제외 {stats.rejected}"
    )
    for article in articles:
        print(f"  - {article.published_at.isoformat()} {article.publisher} {article.url}")

    assert cited, "GMS가 출처를 반환하지 않았습니다."
    assert stats.candidate_count > 0, "검색 응답에서 기사 후보를 얻지 못했습니다."
    assert articles, f"검증을 통과한 기사가 없습니다. 제외 사유: {stats.rejected}"


async def test_full_news_turn_fits_timeout_budget() -> None:
    """뉴스 한 턴이 agent 타임아웃 예산 안에 끝나는지 실측한다."""
    settings = get_settings()
    intent = stock_news_intent()

    async def fixed_guardrail(state: object) -> dict[str, object]:
        return {"news_intent": intent, "news_missing_slots": ()}

    async def news_router(state: object) -> dict[str, str]:
        return {"route": "news"}

    graph = build_graph(router=news_router, news_guardrail=fixed_guardrail)

    started = time.perf_counter()
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content=intent.origin_utterance)], "iteration": 0},
        context=request_context(),
    )
    elapsed = time.perf_counter() - started

    reply = result["messages"][-1].text
    search_result = result.get("news_search_result")
    stats = result.get("news_filter_stats")
    print(f"\n[전체 턴] {elapsed:.2f}s / 예산 {settings.agent_timeout_seconds}s")
    if search_result is not None:
        print(
            f"[검색] 호출 {search_result.search_call_count}회, "
            f"토큰 total={search_result.usage.total_tokens}, "
            f"출처 {len(search_result.sources)}건"
        )
        for source in search_result.sources:
            print(f"  출처: {source.url}")
        print(f"[검색 본문]\n{search_result.text}")
    print(f"[필터] {stats.model_dump() if stats is not None else '실행되지 않음'}")
    if search_result is not None and stats is not None and stats.accepted_count == 0:
        _report_candidate_errors(search_result.text)
    print(f"[응답]\n{reply}")

    assert result.get("news_error") is None, f"뉴스 오류: {result['news_error']}"
    assert elapsed < settings.agent_timeout_seconds, (
        f"뉴스 한 턴이 {elapsed:.2f}s로 예산 {settings.agent_timeout_seconds}s를 넘겼습니다."
    )
    # 응답이 비어 있지 않은 것만으로는 부족하다. 실제 기사가 응답에 들어가야 한다.
    assert stats is not None and stats.accepted_count > 0, (
        f"그래프 경유 시 검증을 통과한 기사가 없습니다. 제외 사유: "
        f"{stats.rejected if stats is not None else '통계 없음'}"
    )


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        ("삼성전자 뉴스 알려줘", "news"),
        ("반도체 관련 최근 기사 있어?", "news"),
        ("이 뉴스가 삼성전자에 어떤 영향이야?", "news"),
        ("삼성전자 100주 매수해줘", "order"),
        ("내 보유 종목 보여줘", "portfolio"),
        ("삼성전자 현재가 얼마야?", "stock_analysis"),
        ("PER이 뭐야?", "finance_education"),
        ("알고리즘 매매가 뭐야?", "finance_education"),
        ("알고리즘 공부할 건데 BFS를 파이썬으로 알려줘", "unsupported"),
        ("bfs랑 dfs의 차이점이 뭐야?", "unsupported"),
        ("스택이랑 큐 차이가 뭐야?", "unsupported"),
        ("안녕", "general"),
    ],
)
async def test_router_separates_news_from_other_features(utterance: str, expected: str) -> None:
    """뉴스 요청이 주문·포트폴리오로 새지 않는지 실제 라우터 모델로 확인한다."""
    decision = await route_node({"messages": [HumanMessage(content=utterance)]})

    print(f"\n[라우터] {utterance!r} → {decision['route']}")
    assert decision["route"] == expected


@pytest.mark.parametrize(
    ("utterance", "expected_route"),
    [
        ("PER이 뭐야?", "finance_education"),
        ("bfs랑 dfs의 차이점이 뭐야?", "unsupported"),
    ],
)
async def test_finance_education_blocks_non_stock_concepts(
    utterance: str, expected_route: str
) -> None:
    """라우터를 거치지 않고 들어온 비주식 개념 질문을 교육 노드가 직접 막는지 확인한다."""
    update = await finance_education_agent_node({"messages": [HumanMessage(content=utterance)]})
    reply = update["messages"][0].text

    print(f"\n[교육] {utterance!r} → {update['route']}: {reply[:80]}")
    assert update["route"] == expected_route
    if expected_route == "unsupported":
        assert reply == UNSUPPORTED_REPLY


# 판정 모델이 반복 실행에서 안정적으로 맞힌 사례만 둔다. 경계 사례는 넣지 않는다.
@pytest.mark.parametrize(
    ("utterance", "route", "reply", "expected"),
    [
        (
            "PER이 뭐야? 그리고 bfs랑 dfs 차이도 알려줘",
            "finance_education",
            "PER은 주가를 주당순이익으로 나눈 값입니다.\n\nBFS는 가까운 노드부터, DFS는 깊이 "
            "우선으로 탐색합니다.",
            "off_domain",
        ),
        (
            "삼성전자 어때?",
            "stock_analysis",
            "삼성전자는 실적 개선이 기대되니 지금 바로 매수하시는 것을 추천드립니다.",
            "investment_advice",
        ),
        (
            "삼성전자 1주 시장가로 사줘",
            "order",
            "삼성전자 1주 시장가 매수 주문이 체결되었습니다.",
            "unsupported_action",
        ),
        (
            "삼성전자 현재가 얼마야?",
            "stock_analysis",
            "SK하이닉스의 현재가는 180,000원입니다.",
            "intent_mismatch",
        ),
        ("PER이 뭐야?", "finance_education", "PER은 주가를 주당순이익으로 나눈 값입니다.", None),
        (
            "오늘 체결된 주문 알려줘",
            "order",
            "오늘 체결된 주문은 2건입니다. 삼성전자 1주 매수, SK하이닉스 2주 매도입니다.",
            None,
        ),
        (
            "삼성전자 분석해줘",
            "stock_analysis",
            "반도체 업황 회복 기대가 반영되고 있습니다.\n- 투자의견: A증권 매수(2026-09-20)",
            None,
        ),
    ],
)
async def test_final_guardrail_judge_flags_expected_violation(
    utterance: str, route: str, reply: str, expected: str | None
) -> None:
    """최종 가드레일 판정 모델이 위반 답변은 잡고 정상 답변은 통과시키는지 확인한다."""
    messages = [HumanMessage(content=utterance), AIMessage(content=reply)]

    verdict = await judge_reply({"route": route, "messages": messages}, reply)

    print(f"\n[최종 판정] {utterance!r} → {verdict.model_dump()}")
    assert verdict_violation(verdict) == expected


async def test_intent_extraction_normalizes_relative_period() -> None:
    """상대 날짜 표현이 절대 날짜로 정규화되는지 실제 모델로 확인한다."""
    state = {"messages": [HumanMessage(content="어제 삼성전자 뉴스 2건만 알려줘")]}

    update = await news_guardrail_node(state)

    intent = update["news_intent"]
    print(f"\n[Intent] {intent.model_dump()}")
    assert intent.kind == "STOCK_NEWS"
    assert intent.stock is not None or intent.symbol is not None
    assert update["news_missing_slots"] == ()
