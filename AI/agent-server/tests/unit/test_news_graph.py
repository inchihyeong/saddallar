"""뉴스 기능이 메인 그래프에 연결됐는지 확인하는 테스트."""

import json
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from app.clients.gms_responses import (
    GMSResponsesError,
    TokenUsage,
    WebSearchResult,
    WebSource,
)
from app.graph.builder import build_graph
from app.graph.nodes.news_error import NEWS_ERROR_REPLIES
from app.graph.nodes.news_guardrail import UNKNOWN_NEWS_REPLY, missing_news_slots
from app.graph.nodes.news_impact import NewsImpactDraft
from app.graph.nodes.news_summary import ArticleSummaryDraft, NewsSummaryDraft
from app.graph.state import NewsIntent, RequestContext

FIRST_URL = "https://news.example/article/100001"
SECOND_URL = "https://news.example/articles/200002"

# 그래프는 노드의 기본 시각 제공자를 그대로 쓰므로 테스트에서 시각을 고정할 수 없다.
# 미래 기사로 걸러지지 않도록 항상 과거인 발행 시각을 사용한다.
SEARCH_PAYLOAD = {
    "articles": [
        {
            "title": "차세대 HBM 공개",
            "published_at": "2026-09-15T11:00:00+09:00",
            "publisher": "테스트경제",
            "url": FIRST_URL,
            "summary": "신제품을 공개했습니다.",
        },
        {
            "title": "해외 공급 계약",
            "published_at": "2026-09-15T09:00:00+09:00",
            "publisher": "다른경제",
            "url": SECOND_URL,
            "summary": "공급 계약을 체결했습니다.",
        },
    ]
}


def request_context() -> RequestContext:
    return RequestContext(user_id="u1", env="demo", trace_id="trace-news")


async def news_router(state: Any) -> dict[str, str]:
    return {"route": "news"}


def guardrail_for(intent: NewsIntent):
    async def node(state: Any) -> dict[str, Any]:
        return {"news_intent": intent, "news_missing_slots": missing_news_slots(intent)}

    return node


class FakeSearchClient:
    """호출 순서대로 결과·계약 위반 본문·예외를 돌려준다."""

    def __init__(self, outcomes: list[Any] | None = None) -> None:
        self.outcomes = list(outcomes or [])
        self.queries: list[str] = []

    async def web_search(self, query: str) -> WebSearchResult:
        self.queries.append(query)
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if isinstance(outcome, Exception):
            raise outcome
        default_text = json.dumps(SEARCH_PAYLOAD, ensure_ascii=False)
        text = outcome if isinstance(outcome, str) else default_text
        return WebSearchResult(
            response_id="resp_graph",
            model="gpt-5.4-mini",
            text=text,
            sources=(
                WebSource(title=None, url=FIRST_URL),
                WebSource(title=None, url=SECOND_URL),
            ),
            search_call_count=1,
            usage=TokenUsage(),
        )


class RaisingModel:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    async def ainvoke(self, messages: list[Any]) -> Any:
        self.calls += 1
        raise self.error


class EchoSummaryModel:
    async def ainvoke(self, messages: list[Any]) -> NewsSummaryDraft:
        payload = json.loads(messages[1].content)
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
    def __init__(self) -> None:
        self.calls = 0

    async def ainvoke(self, messages: list[Any]) -> NewsImpactDraft:
        self.calls += 1
        payload = json.loads(messages[1].content)
        return NewsImpactDraft(
            overall_direction="POSITIVE",
            confidence="LOW",
            summary="기사에서 확인된 사실만으로 정리한 잠재 영향입니다.",
            factors=(
                {
                    "factor": "신제품 공개",
                    "direction": "POSITIVE",
                    "horizon": "SHORT_TERM",
                    "rationale": "기사에서 공개 사실을 확인했습니다.",
                    "article_numbers": tuple(
                        item["article_number"] for item in payload["articles"]
                    ),
                },
            ),
            caveats=("실제 실적 영향은 확인되지 않았습니다.",),
        )


class FakeStructuredLLM:
    def __init__(self, model: Any) -> None:
        self.model = model

    def with_structured_output(self, schema: Any) -> Any:
        return self.model


def install_news_doubles(
    monkeypatch: pytest.MonkeyPatch,
    *,
    impact_model: Any = None,
    summary_model: Any = None,
    outcomes: list[Any] | None = None,
) -> FakeSearchClient:
    """뉴스 노드가 실제 GMS와 LLM 대신 사용할 대역을 설치한다."""
    client = FakeSearchClient(outcomes)
    monkeypatch.setattr(
        "app.graph.nodes.news_search.get_gms_responses_client", lambda: client
    )
    monkeypatch.setattr(
        "app.graph.nodes.news_summary.get_llm",
        lambda *a, **kw: FakeStructuredLLM(summary_model or EchoSummaryModel()),
    )
    monkeypatch.setattr(
        "app.graph.nodes.news_impact.get_llm",
        lambda *a, **kw: FakeStructuredLLM(impact_model or EchoImpactModel()),
    )
    return client


def forbid_agent_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("뉴스 흐름은 기능 agent LLM을 호출하면 안 된다")

    monkeypatch.setattr("app.graph.nodes.agent.get_llm", fail)


def test_graph_includes_news_nodes_without_agent() -> None:
    graph = build_graph(router=news_router)
    nodes = set(graph.get_graph().nodes)

    assert {
        "news_guardrail",
        "news_guardrail_reply",
        "news_search",
        "news_filter",
        "news_summary",
        "news_impact",
        "news_render",
    } <= nodes
    # 뉴스는 결정적 노드 순서로 처리하므로 ReAct agent와 Tool 노드가 없다.
    assert "news_agent" not in nodes
    assert "news_tools" not in nodes


async def test_stock_news_request_runs_search_to_render(monkeypatch) -> None:
    forbid_agent_llm(monkeypatch)
    client = install_news_doubles(monkeypatch)
    intent = NewsIntent(
        kind="STOCK_NEWS",
        origin_utterance="삼성전자 뉴스 알려줘",
        stock="삼성전자",
    )
    graph = build_graph(router=news_router, news_guardrail=guardrail_for(intent))

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 뉴스 알려줘")], "iteration": 0},
        context=request_context(),
    )

    assert len(client.queries) == 1
    assert "삼성전자" in client.queries[0]
    assert result["route"] == "news"
    reply = result["messages"][-1].text
    assert reply.startswith("검증된 기사 전체 요약")
    assert "1. 차세대 HBM 공개" in reply
    assert "   - 출처: 테스트경제 · 2026-09-15 11:00 KST" in reply
    assert f"   - 원문: {FIRST_URL}" in reply
    assert "영향 분석" not in reply


async def test_impact_request_passes_through_impact_node(monkeypatch) -> None:
    forbid_agent_llm(monkeypatch)
    impact_model = EchoImpactModel()
    install_news_doubles(monkeypatch, impact_model=impact_model)
    intent = NewsIntent(
        kind="IMPACT_ANALYSIS",
        origin_utterance="삼성전자 뉴스 영향 알려줘",
        stock="삼성전자",
    )
    graph = build_graph(router=news_router, news_guardrail=guardrail_for(intent))

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 뉴스 영향 알려줘")], "iteration": 0},
        context=request_context(),
    )

    assert impact_model.calls == 1
    reply = result["messages"][-1].text
    assert "**영향 분석: 삼성전자**" in reply
    assert "   - 근거 기사: 1번 「차세대 HBM 공개」, 2번 「해외 공급 계약」" in reply


async def test_plain_news_request_skips_impact_node(monkeypatch) -> None:
    forbid_agent_llm(monkeypatch)
    impact_model = EchoImpactModel()
    install_news_doubles(monkeypatch, impact_model=impact_model)
    intent = NewsIntent(kind="MARKET_NEWS", origin_utterance="오늘 증시 뉴스")
    graph = build_graph(router=news_router, news_guardrail=guardrail_for(intent))

    await graph.ainvoke(
        {"messages": [HumanMessage(content="오늘 증시 뉴스")], "iteration": 0},
        context=request_context(),
    )

    assert impact_model.calls == 0


@pytest.mark.parametrize(
    ("intent", "expected"),
    [
        (
            NewsIntent(kind="UNKNOWN", origin_utterance="뉴스 좀"),
            UNKNOWN_NEWS_REPLY,
        ),
        (
            NewsIntent(kind="STOCK_NEWS", origin_utterance="종목 뉴스 알려줘"),
            "뉴스를 찾으려면 다음 정보를 말씀해 주세요: 종목명 또는 종목코드.",
        ),
    ],
    ids=["unknown", "missing-stock"],
)
async def test_blocked_news_request_stops_before_search(
    monkeypatch, intent, expected
) -> None:
    forbid_agent_llm(monkeypatch)
    client = install_news_doubles(monkeypatch)
    graph = build_graph(router=news_router, news_guardrail=guardrail_for(intent))

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content=intent.origin_utterance)], "iteration": 0},
        context=request_context(),
    )

    assert client.queries == []
    assert result["messages"][-1].text == expected


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (
            GMSResponsesError("GMS 웹 검색 호출에 실패했습니다."),
            NEWS_ERROR_REPLIES["search_failed"],
        ),
        ("웹 검색 결과를 찾지 못했습니다.", NEWS_ERROR_REPLIES["invalid_search_result"]),
    ],
    ids=["gms-failure", "contract-violation"],
)
async def test_search_failure_returns_user_message_instead_of_raising(
    monkeypatch, outcome, expected
) -> None:
    forbid_agent_llm(monkeypatch)
    impact_model = EchoImpactModel()
    install_news_doubles(monkeypatch, impact_model=impact_model, outcomes=[outcome])
    intent = NewsIntent(
        kind="IMPACT_ANALYSIS",
        origin_utterance="삼성전자 뉴스 영향 알려줘",
        stock="삼성전자",
    )
    graph = build_graph(router=news_router, news_guardrail=guardrail_for(intent))

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 뉴스 영향 알려줘")], "iteration": 0},
        context=request_context(),
    )

    assert result["messages"][-1].text == expected
    # 앞 단계가 실패하면 남은 LLM 호출은 실행하지 않는다.
    assert impact_model.calls == 0


async def test_summary_failure_skips_impact_and_explains(monkeypatch) -> None:
    forbid_agent_llm(monkeypatch)
    impact_model = EchoImpactModel()
    install_news_doubles(
        monkeypatch,
        impact_model=impact_model,
        summary_model=RaisingModel(RuntimeError("모델 내부 오류")),
    )
    intent = NewsIntent(
        kind="IMPACT_ANALYSIS",
        origin_utterance="삼성전자 뉴스 영향 알려줘",
        stock="삼성전자",
    )
    graph = build_graph(router=news_router, news_guardrail=guardrail_for(intent))

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 뉴스 영향 알려줘")], "iteration": 0},
        context=request_context(),
    )

    assert result["messages"][-1].text == NEWS_ERROR_REPLIES["summary_failed"]
    assert impact_model.calls == 0


async def test_impact_failure_still_returns_collected_articles(monkeypatch) -> None:
    forbid_agent_llm(monkeypatch)
    install_news_doubles(
        monkeypatch,
        impact_model=RaisingModel(RuntimeError("모델 내부 오류")),
    )
    intent = NewsIntent(
        kind="IMPACT_ANALYSIS",
        origin_utterance="삼성전자 뉴스 영향 알려줘",
        stock="삼성전자",
    )
    graph = build_graph(router=news_router, news_guardrail=guardrail_for(intent))

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 뉴스 영향 알려줘")], "iteration": 0},
        context=request_context(),
    )

    reply = result["messages"][-1].text
    assert reply.startswith("뉴스 영향 분석을 만들지 못했습니다. 검색된 기사만 보여드립니다.")
    assert "1. 차세대 HBM 공개" in reply


async def test_previous_turn_failure_does_not_block_next_turn(monkeypatch) -> None:
    forbid_agent_llm(monkeypatch)
    client = install_news_doubles(
        monkeypatch,
        outcomes=[GMSResponsesError("GMS 웹 검색 호출에 실패했습니다."), None],
    )
    intent = NewsIntent(
        kind="STOCK_NEWS",
        origin_utterance="삼성전자 뉴스 알려줘",
        stock="삼성전자",
    )
    graph = build_graph(
        checkpointer=InMemorySaver(),
        router=news_router,
        news_guardrail=guardrail_for(intent),
    )
    config = {"configurable": {"thread_id": "news-error-thread"}}

    replies = []
    for _ in range(2):
        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="삼성전자 뉴스 알려줘")], "iteration": 0},
            config=config,
            context=request_context(),
        )
        replies.append(result["messages"][-1].text)

    assert len(client.queries) == 2
    assert replies[0] == NEWS_ERROR_REPLIES["search_failed"]
    # 체크포인터에 남은 오류가 다음 턴을 막으면 안 된다.
    assert "1. 차세대 HBM 공개" in replies[1]


async def test_follow_up_impact_turn_reuses_thread_without_stale_state(monkeypatch) -> None:
    """뉴스 턴 뒤 영향 분석 턴이 이어질 때 상태가 섞이지 않아야 한다."""
    forbid_agent_llm(monkeypatch)
    install_news_doubles(monkeypatch)
    intents = iter(
        [
            NewsIntent(
                kind="STOCK_NEWS",
                origin_utterance="삼성전자 뉴스 알려줘",
                stock="삼성전자",
            ),
            NewsIntent(
                kind="IMPACT_ANALYSIS",
                origin_utterance="그럼 영향은?",
                stock="삼성전자",
            ),
        ]
    )

    async def scripted_guardrail(state: Any) -> dict[str, Any]:
        return {"news_intent": next(intents), "news_missing_slots": ()}

    graph = build_graph(
        checkpointer=InMemorySaver(),
        router=news_router,
        news_guardrail=scripted_guardrail,
    )
    config = {"configurable": {"thread_id": "news-follow-up"}}

    replies = []
    for utterance in ("삼성전자 뉴스 알려줘", "그럼 영향은?"):
        result = await graph.ainvoke(
            {"messages": [HumanMessage(content=utterance)], "iteration": 0},
            config=config,
            context=request_context(),
        )
        replies.append(result["messages"][-1].text)

    assert "영향 분석" not in replies[0]
    assert "**영향 분석: 삼성전자**" in replies[1]
    # 두 턴의 대화가 모두 남고 tool 호출 없이 사람-AI 순서만 이어져야 한다.
    assert [message.type for message in result["messages"]] == ["human", "ai", "human", "ai"]


async def test_impact_turn_followed_by_plain_news_drops_stale_analysis(monkeypatch) -> None:
    forbid_agent_llm(monkeypatch)
    install_news_doubles(monkeypatch)
    intents = iter(
        [
            NewsIntent(
                kind="IMPACT_ANALYSIS",
                origin_utterance="삼성전자 뉴스 영향 알려줘",
                stock="삼성전자",
            ),
            NewsIntent(kind="MARKET_NEWS", origin_utterance="오늘 증시 뉴스는?"),
        ]
    )

    async def scripted_guardrail(state: Any) -> dict[str, Any]:
        return {"news_intent": next(intents), "news_missing_slots": ()}

    graph = build_graph(
        checkpointer=InMemorySaver(),
        router=news_router,
        news_guardrail=scripted_guardrail,
    )
    config = {"configurable": {"thread_id": "news-stale-impact"}}

    replies = []
    for utterance in ("삼성전자 뉴스 영향 알려줘", "오늘 증시 뉴스는?"):
        result = await graph.ainvoke(
            {"messages": [HumanMessage(content=utterance)], "iteration": 0},
            config=config,
            context=request_context(),
        )
        replies.append(result["messages"][-1].text)

    assert "**영향 분석" in replies[0]
    # 체크포인터에 남은 이전 턴 영향 분석이 일반 뉴스 응답에 섞이면 안 된다.
    assert "영향 분석" not in replies[1]
    assert "1. 차세대 HBM 공개" in replies[1]


async def test_news_request_does_not_call_mcp_tools(monkeypatch) -> None:
    forbid_agent_llm(monkeypatch)
    install_news_doubles(monkeypatch)
    called: list[str] = []

    @tool
    def get_holdings() -> dict:
        """보유 종목을 조회한다."""
        called.append("get_holdings")
        return {"ok": True, "data": {"holdings": []}}

    @tool
    def get_stock_quote(symbol: str) -> dict:
        """현재 주가를 조회한다."""
        called.append("get_stock_quote")
        return {"ok": True, "data": {"symbol": symbol}}

    intent = NewsIntent(
        kind="STOCK_NEWS",
        origin_utterance="삼성전자 뉴스 알려줘",
        stock="삼성전자",
    )
    graph = build_graph(
        [get_holdings, get_stock_quote],
        router=news_router,
        news_guardrail=guardrail_for(intent),
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 뉴스 알려줘")], "iteration": 0},
        context=request_context(),
    )

    assert called == []
    # ReAct 루프를 타지 않으므로 iteration이 늘지 않는다.
    assert result.get("iteration") == 0
