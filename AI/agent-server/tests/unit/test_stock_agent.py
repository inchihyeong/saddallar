"""종목 분석 Agent의 전체 분기와 다중 턴 상태를 검증한다."""

import json
from typing import Any, Literal

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from app.graph.builder import build_graph
from app.graph.nodes.stock_analysis_prompt import StockAnalysisNarrativeDraft
from app.graph.nodes.stock_error import STOCK_ANALYSIS_ERROR_REPLIES
from app.graph.state import GraphState, RequestContext, StockAnalysisIntent


async def stock_router(state: GraphState) -> dict[str, str]:
    """테스트 요청을 종목 분석 전용 그래프로 보낸다."""
    return {"route": "stock_analysis"}


def request_context() -> RequestContext:
    return RequestContext(user_id="u1", env="demo", trace_id="trace-stock-agent")


class FakeStructuredModel:
    """structured output 경계를 유지하면서 응답을 순서대로 반환한다."""

    def __init__(self, responses: list[Any]):
        self.responses = list(responses)
        self.calls: list[Any] = []
        self.schemas: list[Any] = []

    def with_structured_output(self, schema: Any) -> FakeStructuredModel:
        self.schemas.append(schema)
        return self

    async def ainvoke(self, messages: Any) -> Any:
        self.calls.append(messages)
        if not self.responses:
            raise AssertionError("준비되지 않은 LLM 호출입니다.")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def install_stock_models(
    monkeypatch: pytest.MonkeyPatch,
    *,
    intents: list[Any],
    narratives: list[Any] | None = None,
) -> tuple[FakeStructuredModel, FakeStructuredModel]:
    """기본 Intent·Prompt 노드가 사용할 LLM만 테스트 대역으로 바꾼다."""
    intent_model = FakeStructuredModel(intents)
    narrative_model = FakeStructuredModel(narratives or [])
    monkeypatch.setattr(
        "app.graph.nodes.stock_identification.get_llm",
        lambda *args, **kwargs: intent_model,
    )
    monkeypatch.setattr(
        "app.graph.nodes.stock_analysis_prompt.get_llm",
        lambda *args, **kwargs: narrative_model,
    )
    return intent_model, narrative_model


def quote_data(
    symbol: str = "005930",
    *,
    name: str = "삼성전자",
    price: int = 75_000,
) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "name": name,
        "market": "KOSPI",
        "sector": "전기전자",
        "price": price,
        "change": 1_000,
        "changeRate": 1.35,
        "open": 74_200,
        "high": 75_500,
        "low": 74_000,
        "prevClose": 74_000,
        "volume": 12_345_678,
        "tickSize": 100,
        "upperLimit": 96_200,
        "lowerLimit": 51_800,
        "per": 15.2,
        "pbr": 1.4,
        "eps": 4_934,
        "bps": 53_571,
        "high52w": 80_000,
        "low52w": 52_000,
        "marketCap": 4_470_000,
        "sharesOutstanding": 5_969_782_550,
        "isHalted": False,
        "isAdminIssue": False,
        "asOf": "2026-09-16T10:00:00+09:00",
    }


def history_data(symbol: str = "005930", period: str = "3M") -> dict[str, Any]:
    return {
        "symbol": symbol,
        "name": "삼성전자",
        "period": period,
        "from": "2026-06-16",
        "to": "2026-09-16",
        "dataPoints": 14,
        "startPrice": 68_000,
        "endPrice": 75_000,
        "change": 7_000,
        "changeRate": 10.29,
        "high": 78_000,
        "highDate": "2026-09-10",
        "low": 65_000,
        "lowDate": "2026-06-20",
        "avgVolume": 11_000_000,
        "volumeTrend": "증가",
        "trend": "상승",
        "volatility": 1.85,
    }


def opinion_data(symbol: str = "005930") -> dict[str, Any]:
    return {
        "symbol": symbol,
        "name": "삼성전자",
        "currentPrice": 75_000,
        "opinionCount": 1,
        "returned": 1,
        "consensus": {"매수": 1},
        "opinions": [
            {
                "date": "2026-09-15",
                "brokerage": "한국증권",
                "opinion": "BUY",
                "opinionLabel": "매수",
                "prevOpinion": "중립",
                "targetPrice": 90_000,
                "gapRate": 20.0,
            }
        ],
        "asOf": "2026-09-16T10:00:00+09:00",
    }


def make_stock_tools(
    *,
    search_responses: dict[str, dict[str, Any]] | None = None,
    quote_responses: dict[str, dict[str, Any]] | None = None,
    history_responses: dict[tuple[str, str], dict[str, Any]] | None = None,
    opinion_responses: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[Any], list[tuple[str, dict[str, Any]]]]:
    """호출 기록과 함께 종목 분석 MCP Tool 대역을 만든다."""
    searches = search_responses or {}
    quotes = quote_responses or {}
    histories = history_responses or {}
    opinions = opinion_responses or {}
    calls: list[tuple[str, dict[str, Any]]] = []

    @tool
    def search_stock(query: str, limit: int) -> dict[str, Any]:
        """종목명을 검색한다."""
        args = {"query": query, "limit": limit}
        calls.append(("search_stock", args))
        if query not in searches:
            raise AssertionError(f"예상하지 못한 종목 검색입니다: {query}")
        return searches[query]

    @tool
    def get_stock_quote(symbol: str) -> dict[str, Any]:
        """현재 시세와 기본정보를 조회한다."""
        args = {"symbol": symbol}
        calls.append(("get_stock_quote", args))
        if symbol not in quotes:
            raise AssertionError(f"예상하지 못한 현재 시세 조회입니다: {symbol}")
        return quotes[symbol]

    @tool
    def get_price_history(
        symbol: str,
        period: Literal["1W", "1M", "3M", "1Y"],
    ) -> dict[str, Any]:
        """기간 시세를 조회한다."""
        args = {"symbol": symbol, "period": period}
        calls.append(("get_price_history", args))
        key = (symbol, period)
        if key not in histories:
            raise AssertionError(f"예상하지 못한 기간 시세 조회입니다: {key}")
        return histories[key]

    @tool
    def get_investment_opinion(symbol: str, days: int, limit: int) -> dict[str, Any]:
        """증권사 투자의견을 조회한다."""
        args = {"symbol": symbol, "days": days, "limit": limit}
        calls.append(("get_investment_opinion", args))
        if symbol not in opinions:
            raise AssertionError(f"예상하지 못한 투자의견 조회입니다: {symbol}")
        return opinions[symbol]

    return (
        [search_stock, get_stock_quote, get_price_history, get_investment_opinion],
        calls,
    )


def quote_narrative(*, overview: str = "검증된 현재 시세를 정리했습니다.") -> dict[str, Any]:
    return {
        "overview": overview,
        "quote_comment": "거래 상태와 업종 정보를 확인했습니다.",
        "trend_comment": None,
        "opinion_comment": None,
        "caveats": ["조회 정보는 변동될 수 있으며 투자 판단을 대신하지 않습니다."],
    }


def assert_every_tool_call_has_one_result(messages: list[Any]) -> None:
    planned_ids: list[str] = []
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        for call in message.tool_calls:
            call_id = call.get("id")
            assert isinstance(call_id, str)
            planned_ids.append(call_id)
    tool_results = [message for message in messages if isinstance(message, ToolMessage)]
    answered_ids: list[str] = []
    for message in tool_results:
        tool_call_id = message.tool_call_id
        assert tool_call_id is not None
        answered_ids.append(tool_call_id)
    assert len(planned_ids) == len(set(planned_ids))
    assert sorted(answered_ids) == sorted(planned_ids)


async def test_default_nodes_run_full_stock_analysis_pipeline(monkeypatch) -> None:
    intent_model, narrative_model = install_stock_models(
        monkeypatch,
        intents=[
            {
                "origin_utterance": "모델이 바꾼 문장",
                "stock": "삼성전자",
                "symbol": None,
                "aspects": ["QUOTE_BASIC", "TREND", "OPINION"],
                "period": "3M",
            }
        ],
        narratives=[
            {
                "overview": "검증된 세 분석 항목을 함께 정리했습니다.",
                "quote_comment": "거래 상태와 업종 정보를 확인했습니다.",
                "trend_comment": "가격과 거래량의 방향을 함께 확인했습니다.",
                "opinion_comment": "증권사별 의견과 출처를 확인했습니다.",
                "caveats": ["조회 정보는 변동될 수 있으며 투자 판단을 대신하지 않습니다."],
            }
        ],
    )
    tools, calls = make_stock_tools(
        search_responses={
            "삼성전자": {
                "ok": True,
                "data": {"results": [{"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}]},
            }
        },
        quote_responses={"005930": {"ok": True, "data": quote_data()}},
        history_responses={("005930", "3M"): {"ok": True, "data": history_data()}},
        opinion_responses={"005930": {"ok": True, "data": opinion_data()}},
    )
    graph = build_graph(tools, router=stock_router)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 세 달 종목 분석해줘")]},
        context=request_context(),
    )

    assert intent_model.schemas == [StockAnalysisIntent]
    assert narrative_model.schemas == [StockAnalysisNarrativeDraft]
    assert result["stock_analysis_intent"].origin_utterance == "삼성전자 세 달 종목 분석해줘"
    assert calls[0] == ("search_stock", {"query": "삼성전자", "limit": 5})
    assert {name for name, _ in calls[1:]} == {
        "get_stock_quote",
        "get_price_history",
        "get_investment_opinion",
    }
    prompt_payload = json.loads(narrative_model.calls[0][1].text)
    assert prompt_payload["target"] == {"name": "삼성전자", "market": "KOSPI"}
    assert all(section["available"] for section in prompt_payload["evidence"].values())
    reply = result["messages"][-1].text
    assert "삼성전자(005930) 종목 분석" in reply
    assert "현재가: 75,000원" in reply
    assert "기간 등락: +7,000원 (+10.29%)" in reply
    assert "2026-09-15 · 한국증권" in reply
    assert_every_tool_call_has_one_result(result["messages"])


@pytest.mark.parametrize(
    ("intent", "search_payload", "expected_status", "expected_reply"),
    [
        (
            {"stock": "없는회사", "symbol": None},
            {"ok": True, "data": {"results": []}},
            "NOT_FOUND",
            "정확히 일치하는 종목을 찾지 못했습니다",
        ),
        (
            {"stock": "삼성", "symbol": None},
            {
                "ok": True,
                "data": {"results": [{"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}]},
            },
            "AMBIGUOUS",
            "정확한 종목명이나 종목코드를 말씀해 주세요",
        ),
        (
            {"stock": "삼성전자", "symbol": "000660"},
            {
                "ok": True,
                "data": {"results": [{"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}]},
            },
            "MISMATCH",
            "종목명과 종목코드가 서로 일치하지 않습니다",
        ),
        (
            {"stock": "삼성전자", "symbol": None},
            {
                "ok": False,
                "error": {
                    "code": "UPSTREAM_TIMEOUT",
                    "message": "검색 제공처가 응답하지 않았습니다.",
                    "retryable": True,
                },
            },
            "SEARCH_FAILED",
            "종목 검색에 실패했습니다",
        ),
        (
            {"stock": "삼성전자", "symbol": None},
            {"ok": True, "data": {"results": "잘못된 형식"}},
            "INVALID_RESULT",
            "종목 검색 결과를 확인하지 못했습니다",
        ),
    ],
)
async def test_search_terminal_states_stop_before_data_tools_and_prompt(
    monkeypatch,
    intent: dict[str, Any],
    search_payload: dict[str, Any],
    expected_status: str,
    expected_reply: str,
) -> None:
    query = intent["stock"]
    _, narrative_model = install_stock_models(
        monkeypatch,
        intents=[
            {
                "origin_utterance": "검색 요청",
                **intent,
                "aspects": ["QUOTE_BASIC"],
                "period": None,
            }
        ],
    )
    tools, calls = make_stock_tools(search_responses={query: search_payload})
    graph = build_graph(tools, router=stock_router)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content=f"{query} 현재가 알려줘")]},
        context=request_context(),
    )

    assert result["stock_identification_status"] == expected_status
    assert expected_reply in result["messages"][-1].text
    assert calls == [("search_stock", {"query": query, "limit": 5})]
    assert narrative_model.calls == []
    assert result.get("stock_quote_result") is None
    assert_every_tool_call_has_one_result(result["messages"])


@pytest.mark.parametrize(
    ("intent", "expected_slots", "expected_labels"),
    [
        (
            {"stock": None, "symbol": None, "aspects": ["QUOTE_BASIC"]},
            ("target",),
            ["종목명 또는 육 자리 종목코드"],
        ),
        (
            {"stock": "삼성전자", "symbol": None, "aspects": []},
            ("aspects",),
            ["확인할 항목"],
        ),
        (
            {"stock": None, "symbol": None, "aspects": []},
            ("target", "aspects"),
            ["종목명 또는 육 자리 종목코드", "확인할 항목"],
        ),
    ],
)
async def test_missing_slots_from_default_intent_stop_before_every_tool(
    monkeypatch,
    intent: dict[str, Any],
    expected_slots: tuple[str, ...],
    expected_labels: list[str],
) -> None:
    _, narrative_model = install_stock_models(
        monkeypatch,
        intents=[{"origin_utterance": "모호한 요청", **intent, "period": None}],
    )
    tools, calls = make_stock_tools()
    graph = build_graph(tools, router=stock_router)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="분석해줘")]},
        context=request_context(),
    )

    assert result["stock_analysis_missing_slots"] == expected_slots
    reply = result["messages"][-1].text
    assert all(label in reply for label in expected_labels)
    assert calls == []
    assert narrative_model.calls == []
    assert not any(isinstance(message, ToolMessage) for message in result["messages"])


async def test_name_and_symbol_match_uses_search_identity_and_default_tool_args(
    monkeypatch,
) -> None:
    _, narrative_model = install_stock_models(
        monkeypatch,
        intents=[
            {
                "origin_utterance": "추세와 의견 요청",
                "stock": "삼성전자",
                "symbol": "005930",
                "aspects": ["TREND", "OPINION"],
                "period": None,
            }
        ],
        narratives=[
            {
                "overview": "검증된 추세와 증권사 의견을 정리했습니다.",
                "quote_comment": None,
                "trend_comment": "가격과 거래량의 방향을 함께 확인했습니다.",
                "opinion_comment": "증권사별 의견과 출처를 확인했습니다.",
                "caveats": ["조회 정보는 변동될 수 있으며 투자 판단을 대신하지 않습니다."],
            }
        ],
    )
    tools, calls = make_stock_tools(
        search_responses={
            "삼성전자": {
                "ok": True,
                "data": {
                    "results": [
                        {"symbol": "005930", "name": "삼성전자", "market": "KOSPI"},
                        {"symbol": "005935", "name": "삼성전자우", "market": "KOSPI"},
                    ]
                },
            }
        },
        history_responses={("005930", "1M"): {"ok": True, "data": history_data(period="1M")}},
        opinion_responses={"005930": {"ok": True, "data": opinion_data()}},
    )
    graph = build_graph(tools, router=stock_router)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 005930 추세랑 투자의견 알려줘")]},
        context=request_context(),
    )

    assert result["stock_identification_status"] == "RESOLVED"
    assert result["resolved_stock"].source == "SEARCH_RESULT"
    assert result["resolved_stock"].symbol == "005930"
    assert calls[0] == ("search_stock", {"query": "삼성전자", "limit": 5})
    assert sorted(calls[1:]) == [
        ("get_investment_opinion", {"symbol": "005930", "days": 90, "limit": 10}),
        ("get_price_history", {"symbol": "005930", "period": "1M"}),
    ]
    assert result["stock_quote_result"] is None
    prompt_payload = json.loads(narrative_model.calls[0][1].text)
    assert prompt_payload["evidence"]["quote"]["available"] is False
    reply = result["messages"][-1].text
    assert "삼성전자(005930) 종목 분석" in reply
    assert "**기간 추세 (한 달)**" in reply
    assert "**현재 시세·기본정보**" not in reply
    assert_every_tool_call_has_one_result(result["messages"])


async def test_search_failure_after_success_does_not_render_previous_results(
    monkeypatch,
) -> None:
    _, narrative_model = install_stock_models(
        monkeypatch,
        intents=[
            {
                "origin_utterance": "첫 요청",
                "stock": None,
                "symbol": "005930",
                "aspects": ["QUOTE_BASIC"],
                "period": None,
            },
            {
                "origin_utterance": "둘째 요청",
                "stock": "없는회사",
                "symbol": None,
                "aspects": ["QUOTE_BASIC"],
                "period": None,
            },
        ],
        narratives=[quote_narrative()],
    )
    tools, calls = make_stock_tools(
        search_responses={"없는회사": {"ok": True, "data": {"results": []}}},
        quote_responses={"005930": {"ok": True, "data": quote_data()}},
    )
    graph = build_graph(
        tools,
        checkpointer=InMemorySaver(),
        router=stock_router,
    )
    config: RunnableConfig = {"configurable": {"thread_id": "stock-search-after-success"}}

    first = await graph.ainvoke(
        {"messages": [HumanMessage(content="005930 현재가")]},
        config=config,
        context=request_context(),
    )
    second = await graph.ainvoke(
        {"messages": [HumanMessage(content="없는회사 현재가")]},
        config=config,
        context=request_context(),
    )

    assert "현재가: 75,000원" in first["messages"][-1].text
    assert second["stock_identification_status"] == "NOT_FOUND"
    assert second["resolved_stock"] is None
    assert second["stock_quote_result"] is None
    assert second["stock_analysis_narrative"] is None
    second_reply = second["messages"][-1].text
    assert "정확히 일치하는 종목을 찾지 못했습니다" in second_reply
    assert "75,000원" not in second_reply
    assert calls == [
        ("get_stock_quote", {"symbol": "005930"}),
        ("search_stock", {"query": "없는회사", "limit": 5}),
    ]
    assert len(narrative_model.calls) == 1
    assert_every_tool_call_has_one_result(second["messages"])


async def test_same_thread_uses_only_latest_stock_results(monkeypatch) -> None:
    _, narrative_model = install_stock_models(
        monkeypatch,
        intents=[
            {
                "origin_utterance": "첫 요청",
                "stock": None,
                "symbol": "005930",
                "aspects": ["QUOTE_BASIC"],
                "period": None,
            },
            {
                "origin_utterance": "둘째 요청",
                "stock": None,
                "symbol": "000660",
                "aspects": ["QUOTE_BASIC"],
                "period": None,
            },
        ],
        narratives=[
            quote_narrative(overview="첫 종목의 검증된 시세를 정리했습니다."),
            quote_narrative(overview="새 종목의 검증된 시세를 정리했습니다."),
        ],
    )
    tools, calls = make_stock_tools(
        quote_responses={
            "005930": {"ok": True, "data": quote_data()},
            "000660": {
                "ok": True,
                "data": quote_data("000660", name="SK하이닉스", price=185_000),
            },
        }
    )
    graph = build_graph(
        tools,
        checkpointer=InMemorySaver(),
        router=stock_router,
    )
    config: RunnableConfig = {"configurable": {"thread_id": "stock-target-change"}}

    first = await graph.ainvoke(
        {"messages": [HumanMessage(content="005930 현재가")]},
        config=config,
        context=request_context(),
    )
    second = await graph.ainvoke(
        {"messages": [HumanMessage(content="000660 현재가")]},
        config=config,
        context=request_context(),
    )

    assert "삼성전자(005930) 종목 분석" in first["messages"][-1].text
    second_reply = second["messages"][-1].text
    assert "SK하이닉스(000660) 종목 분석" in second_reply
    assert "현재가: 185,000원" in second_reply
    assert "삼성전자" not in second_reply
    assert "75,000원" not in second_reply
    assert second["resolved_stock"].symbol == "000660"
    assert second["stock_quote_result"].symbol == "000660"
    assert [call for call in calls if call[0] == "get_stock_quote"] == [
        ("get_stock_quote", {"symbol": "005930"}),
        ("get_stock_quote", {"symbol": "000660"}),
    ]
    second_prompt_payload = json.loads(narrative_model.calls[1][1].text)
    assert second_prompt_payload["target"]["name"] == "SK하이닉스"
    assert_every_tool_call_has_one_result(second["messages"])


async def test_intent_failure_after_success_clears_checkpointed_stock_state(
    monkeypatch,
) -> None:
    install_stock_models(
        monkeypatch,
        intents=[
            {
                "origin_utterance": "첫 요청",
                "stock": None,
                "symbol": "005930",
                "aspects": ["QUOTE_BASIC"],
                "period": None,
            },
            RuntimeError("intent model failure"),
        ],
        narratives=[quote_narrative()],
    )
    tools, calls = make_stock_tools(quote_responses={"005930": {"ok": True, "data": quote_data()}})
    graph = build_graph(
        tools,
        checkpointer=InMemorySaver(),
        router=stock_router,
    )
    config: RunnableConfig = {"configurable": {"thread_id": "stock-intent-failure"}}

    first = await graph.ainvoke(
        {"messages": [HumanMessage(content="005930 현재가")]},
        config=config,
        context=request_context(),
    )
    second = await graph.ainvoke(
        {"messages": [HumanMessage(content="이번에는 다른 종목을 봐줘")]},
        config=config,
        context=request_context(),
    )

    assert "현재가: 75,000원" in first["messages"][-1].text
    assert second["messages"][-1].text == STOCK_ANALYSIS_ERROR_REPLIES["INTENT_FAILED"]
    assert second["stock_analysis_error"] == "INTENT_FAILED"
    assert second["stock_analysis_intent"] is None
    assert second["resolved_stock"] is None
    assert second["stock_quote_result"] is None
    assert "75,000원" not in second["messages"][-1].text
    assert calls == [("get_stock_quote", {"symbol": "005930"})]


async def test_partial_tool_failure_keeps_successes_and_limits_prompt_evidence(
    monkeypatch,
) -> None:
    _, narrative_model = install_stock_models(
        monkeypatch,
        intents=[
            {
                "origin_utterance": "복합 요청",
                "stock": None,
                "symbol": "005930",
                "aspects": ["QUOTE_BASIC", "TREND", "OPINION"],
                "period": "3M",
            }
        ],
        narratives=[
            {
                "overview": "확인 가능한 분석 항목만 정리했습니다.",
                "quote_comment": "거래 상태와 업종 정보를 확인했습니다.",
                "trend_comment": None,
                "opinion_comment": "증권사별 의견과 출처를 확인했습니다.",
                "caveats": ["누락된 자료를 고려해 신중하게 해석해야 합니다."],
            }
        ],
    )
    tools, _ = make_stock_tools(
        quote_responses={"005930": {"ok": True, "data": quote_data()}},
        history_responses={
            ("005930", "3M"): {
                "ok": False,
                "error": {
                    "code": "UPSTREAM_TIMEOUT",
                    "message": "기간 시세 제공처가 응답하지 않았습니다.",
                    "retryable": True,
                },
            }
        },
        opinion_responses={"005930": {"ok": True, "data": opinion_data()}},
    )
    graph = build_graph(tools, router=stock_router)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="005930 세 달 분석과 투자의견 알려줘")]},
        context=request_context(),
    )

    prompt_payload = json.loads(narrative_model.calls[0][1].text)
    assert prompt_payload["evidence"]["quote"]["available"] is True
    assert prompt_payload["evidence"]["trend"]["available"] is False
    assert prompt_payload["evidence"]["opinion"]["available"] is True
    assert prompt_payload["errors"] == [{"tool": "get_price_history", "kind": "TOOL_ERROR"}]
    assert result["stock_quote_result"] is not None
    assert result["stock_price_history_result"] is None
    assert result["stock_investment_opinion_result"] is not None
    reply = result["messages"][-1].text
    assert "현재가: 75,000원" in reply
    assert "2026-09-15 · 한국증권" in reply
    assert "**기간 추세**" not in reply
    assert "기간 추세: 기간 시세 제공처가 응답하지 않았습니다." in reply
    assert_every_tool_call_has_one_result(result["messages"])


async def test_result_for_another_symbol_never_reaches_prompt_or_numeric_render(
    monkeypatch,
) -> None:
    _, narrative_model = install_stock_models(
        monkeypatch,
        intents=[
            {
                "origin_utterance": "현재가 요청",
                "stock": None,
                "symbol": "005930",
                "aspects": ["QUOTE_BASIC"],
                "period": None,
            }
        ],
    )
    tools, _ = make_stock_tools(
        quote_responses={
            "005930": {
                "ok": True,
                "data": quote_data("000660", name="SK하이닉스", price=185_000),
            }
        }
    )
    graph = build_graph(tools, router=stock_router)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="005930 현재가")]},
        context=request_context(),
    )

    assert result["stock_quote_result"] is None
    assert len(result["stock_tool_errors"]) == 1
    assert result["stock_tool_errors"][0].kind == "INVALID_RESULT"
    assert narrative_model.calls == []
    reply = result["messages"][-1].text
    assert "현재가:" not in reply
    assert "185,000원" not in reply
    assert "조회 결과 형식을 확인하지 못했습니다." in reply
    assert_every_tool_call_has_one_result(result["messages"])


async def test_prompt_policy_violation_falls_back_to_verified_tool_values(
    monkeypatch,
) -> None:
    _, narrative_model = install_stock_models(
        monkeypatch,
        intents=[
            {
                "origin_utterance": "현재가 요청",
                "stock": None,
                "symbol": "005930",
                "aspects": ["QUOTE_BASIC"],
                "period": None,
            }
        ],
        narratives=[quote_narrative(overview="최근 3개월 흐름을 확인했으니 매수하세요.")],
    )
    tools, _ = make_stock_tools(quote_responses={"005930": {"ok": True, "data": quote_data()}})
    graph = build_graph(tools, router=stock_router)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="005930 현재가")]},
        context=request_context(),
    )

    assert len(narrative_model.calls) == 1
    assert result["stock_analysis_error"] == "PROMPT_FAILED"
    assert result["stock_analysis_narrative"] is None
    assert result["stock_quote_result"] is not None
    reply = result["messages"][-1].text
    assert STOCK_ANALYSIS_ERROR_REPLIES["PROMPT_FAILED"] in reply
    assert "현재가: 75,000원" in reply
    assert "매수하세요" not in reply
    assert_every_tool_call_has_one_result(result["messages"])
