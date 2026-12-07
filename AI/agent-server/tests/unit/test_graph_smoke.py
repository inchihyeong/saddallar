"""기능별 그래프 구조와 Tool 루프 테스트."""

import json
from typing import Literal

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langchain_mcp_adapters.tools import convert_mcp_tool_to_langchain_tool
from langgraph.checkpoint.memory import InMemorySaver
from mcp.types import CallToolResult, TextContent
from mcp.types import Tool as MCPTool

from app.config import get_settings
from app.graph.builder import build_graph
from app.graph.nodes.agent import FINANCE_EDUCATION_FAILED_REPLY
from app.graph.nodes.portfolio_error import PORTFOLIO_ERROR_REPLIES
from app.graph.nodes.portfolio_narrative import create_portfolio_narrative_node
from app.graph.nodes.scope import GENERAL_REPLY, THANKS_REPLY, UNSUPPORTED_REPLY
from app.graph.state import (
    OrderIntent,
    PortfolioIntent,
    RequestContext,
    ResolvedStock,
    StockAnalysisIntent,
    StockAnalysisNarrative,
)


class FakeLLM:
    def __init__(self, replies: list[AIMessage | dict] | None = None):
        self.replies = replies or [AIMessage(content="pong")]
        self.calls: list[list] = []
        self.bound_tool_names: list[str] = []

    def bind_tools(self, tools):
        self.bound_tool_names = [item.name for item in tools]
        return self

    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages, **kwargs):
        self.calls.append(messages)
        return self.replies.pop(0)


async def general_router(state):
    return {"route": "general"}


async def finance_education_router(state):
    return {"route": "finance_education"}


async def unsupported_router(state):
    return {"route": "unsupported"}


async def stock_router(state):
    return {"route": "stock_analysis"}


async def order_router(state):
    return {"route": "order"}


async def portfolio_router(state):
    return {"route": "portfolio"}


def request_context():
    return RequestContext(user_id="u1", env="demo", trace_id="trace-1")


def guardrail_for(intent: OrderIntent):
    async def guardrail_node(state):
        return {"order_intent": intent, "order_missing_slots": ()}

    return guardrail_node


def portfolio_guardrail_for(intent: PortfolioIntent):
    async def guardrail_node(state):
        return {"portfolio_intent": intent}

    return guardrail_node


def test_graph_compiles_with_feature_nodes():
    graph = build_graph(router=general_router)
    nodes = graph.get_graph().nodes

    assert {
        "router",
        "general_reply",
        "finance_education_agent",
        "unsupported_reply",
        "order_agent",
        "order_guardrail",
        "order_guardrail_reply",
        "order_tools",
        "stock_analysis_intent",
        "stock_search_tool_call",
        "stock_identification_tools",
        "stock_search_result",
        "stock_analysis_tool_call",
        "stock_analysis_data_tools",
        "stock_result_guardrail",
        "stock_analysis_prompt",
        "stock_analysis_render",
        "portfolio_guardrail",
        "portfolio_guardrail_reply",
        "portfolio_tool_call",
        "portfolio_tools",
        "portfolio_result_guardrail",
        "portfolio_narrative",
        "portfolio_render",
        "insight_agent",
        "insight_tools",
        "capture_order_approval",
        "order_confirmation",
        "iteration_limit",
        "final_guardrail",
    } <= set(nodes)
    # 포트폴리오는 LLM agent 없이 Intent에 대응하는 Tool을 결정적으로 호출한다.
    assert "portfolio_agent" not in nodes
    # 종목 분석도 범용 ReAct Agent 대신 검증 단계가 고정된 전용 그래프를 사용한다.
    assert "stock_analysis_agent" not in nodes
    assert "stock_analysis_tools" not in nodes


async def test_general_graph_replies_without_llm(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("일반 안내에서 LLM을 호출하면 안 됩니다.")

    monkeypatch.setattr("app.graph.nodes.agent.get_llm", fail_if_called)

    graph = build_graph(router=general_router)
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="안녕")], "iteration": 0},
        context=request_context(),
    )

    assert result["messages"][-1].text == GENERAL_REPLY
    assert result["iteration"] == 0
    assert result["route"] == "general"


async def test_general_thanks_uses_a_deterministic_reply():
    graph = build_graph(router=general_router)
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="고마워!")], "iteration": 0},
        context=request_context(),
    )

    assert result["messages"][-1].text == THANKS_REPLY
    assert result["route"] == "general"


async def test_unsupported_graph_replies_without_llm_or_tool(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("서비스 범위 밖 요청에서 LLM을 호출하면 안 됩니다.")

    monkeypatch.setattr("app.graph.nodes.agent.get_llm", fail_if_called)
    graph = build_graph(router=unsupported_router)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="BFS를 파이썬으로 알려줘")], "iteration": 0},
        context=request_context(),
    )

    assert result["messages"][-1].text == UNSUPPORTED_REPLY
    assert result["iteration"] == 0
    assert result["route"] == "unsupported"
    assert result.get("approval") is None
    assert not any(
        isinstance(message, (AIMessage, ToolMessage)) and getattr(message, "tool_calls", ())
        for message in result["messages"]
    )


async def test_finance_education_uses_utility_model_and_natural_language_history(monkeypatch):
    fake = FakeLLM([{"in_scope": True, "answer": "PER은 주가수익비율입니다."}])
    requested_models: list[str | None] = []

    def fake_get_llm(model=None):
        requested_models.append(model)
        return fake

    monkeypatch.setattr("app.graph.nodes.agent.get_llm", fake_get_llm)
    graph = build_graph(router=finance_education_router)
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="PER이 뭐야?")], "iteration": 0},
        context=request_context(),
    )

    assert requested_models == [get_settings().llm_model_utility]
    assert result["messages"][-1].text == "PER은 주가수익비율입니다."
    assert result["route"] == "finance_education"
    assert fake.calls[0][0].type == "system"


async def test_finance_education_replaces_out_of_scope_answer_with_fixed_reply(monkeypatch):
    # 라우터가 놓친 비주식 질문에 모델이 설명을 써도 사용자에게는 고정 문구만 간다.
    fake = FakeLLM([{"in_scope": False, "answer": "BFS는 너비 우선 탐색입니다."}])
    monkeypatch.setattr("app.graph.nodes.agent.get_llm", lambda *a, **kw: fake)
    graph = build_graph(router=finance_education_router)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="bfs랑 dfs의 차이점이 뭐야?")], "iteration": 0},
        context=request_context(),
    )

    assert result["messages"][-1].text == UNSUPPORTED_REPLY
    assert result["route"] == "unsupported"
    assert all("너비 우선" not in message.text for message in result["messages"])


async def test_finance_education_blank_answer_uses_failure_reply(monkeypatch):
    fake = FakeLLM([{"in_scope": True, "answer": "  "}])
    monkeypatch.setattr("app.graph.nodes.agent.get_llm", lambda *a, **kw: fake)
    graph = build_graph(router=finance_education_router)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="PER이 뭐야?")], "iteration": 0},
        context=request_context(),
    )

    assert result["messages"][-1].text == FINANCE_EDUCATION_FAILED_REPLY
    assert result["route"] == "finance_education"


async def test_order_guardrail_stops_incomplete_order_before_agent(monkeypatch):
    intent = OrderIntent(
        kind="CREATE",
        origin_utterance="삼성전자 매수해줘",
        stock="삼성전자",
        side="BUY",
    )

    async def incomplete_order_guardrail(state):
        return {
            "order_intent": intent,
            "order_missing_slots": ("quantity", "order_type"),
        }

    fake = FakeLLM()
    monkeypatch.setattr("app.graph.nodes.agent.get_llm", lambda *a, **kw: fake)
    graph = build_graph(router=order_router, order_guardrail=incomplete_order_guardrail)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 매수해줘")], "iteration": 0},
        context=request_context(),
    )

    assert result["messages"][-1].text == (
        "주문을 준비하려면 다음 정보를 말씀해 주세요: 수량, 주문 유형(지정가·시장가). "
        "시장가는 지금 가격으로 바로 체결되고, 지정가는 원하는 가격을 직접 정합니다."
    )
    assert fake.calls == []


async def test_stock_graph_uses_dedicated_quote_pipeline_without_agent_llm(monkeypatch):
    calls: list[str] = []

    @tool
    def get_stock_quote(symbol: str) -> dict:
        """현재 주가를 조회한다."""
        calls.append(symbol)
        return {
            "ok": True,
            "data": {
                "symbol": symbol,
                "name": "삼성전자",
                "market": "KOSPI",
                "sector": "전기전자",
                "price": 75000,
                "change": 1000,
                "changeRate": 1.35,
                "open": 74200,
                "high": 75500,
                "low": 74000,
                "prevClose": 74000,
                "volume": 12345678,
                "tickSize": 100,
                "upperLimit": 96200,
                "lowerLimit": 51800,
                "per": 15.2,
                "pbr": 1.4,
                "eps": 4934,
                "bps": 53571,
                "high52w": 80000,
                "low52w": 52000,
                "marketCap": 4470000,
                "sharesOutstanding": 5969782550,
                "isHalted": False,
                "isAdminIssue": False,
                "asOf": "2026-09-16T10:00:00+09:00",
            },
        }

    async def fixed_stock_intent(state):
        return {
            "stock_analysis_intent": StockAnalysisIntent(
                origin_utterance="005930 현재가 알려줘",
                symbol="005930",
                aspects=("QUOTE_BASIC",),
            ),
            "stock_analysis_missing_slots": (),
            "stock_identification_status": "RESOLVED",
            "stock_search_candidates": (),
            "resolved_stock": ResolvedStock(symbol="005930", source="USER_SYMBOL"),
            "stock_identification_error": None,
            "stock_analysis_error": None,
            "stock_quote_result": None,
            "stock_price_history_result": None,
            "stock_investment_opinion_result": None,
            "stock_tool_errors": (),
            "stock_analysis_narrative": None,
        }

    async def fixed_stock_prompt(state):
        return {
            "stock_analysis_narrative": StockAnalysisNarrative(
                overview="검증된 현재 시세와 기본정보입니다.",
                quote_comment="거래 정지나 관리종목 상태가 아닙니다.",
                caveats=("조회 정보는 투자 판단을 대신하지 않습니다.",),
            )
        }

    fake = FakeLLM()
    monkeypatch.setattr("app.graph.nodes.agent.get_llm", lambda *a, **kw: fake)

    graph = build_graph(
        [get_stock_quote],
        router=stock_router,
        stock_intent=fixed_stock_intent,
        stock_prompt=fixed_stock_prompt,
    )
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="005930 현재가 알려줘")], "iteration": 0},
        context=request_context(),
    )

    assert calls == ["005930"]
    assert "현재가: 75,000원" in result["messages"][-1].text
    assert "정성 설명: 거래 정지나 관리종목 상태가 아닙니다." in result["messages"][-1].text
    assert result["stock_quote_result"].price == 75000
    assert fake.calls == []


PORTFOLIO_BALANCE_DATA = {
    "cash": 1000000,
    "settlementD1": 1000000,
    "settlementD2": 1000000,
    "totalEvalAmount": 5000000,
    "totalPurchaseAmount": 3800000,
    "totalProfitLoss": 200000,
    "netAssetAmount": 5000000,
}
PORTFOLIO_HOLDING = {
    "symbol": "005930",
    "name": "삼성전자",
    "qty": 3,
    "sellableQty": 2,
    "avgPrice": 70000,
    "currentPrice": 71000,
    "evalAmount": 213000,
    "profitLoss": 3000,
    "profitLossRate": 1.43,
}
PORTFOLIO_ANALYSIS_DATA = {
    "totalEvalAmount": 1000000,
    "cash": 200000,
    "cashRatio": 20.0,
    "totalProfitLoss": 50000,
    "totalProfitLossRate": 5.26,
    "positions": [],
    "topGainer": None,
    "topLoser": None,
    "positionCount": 0,
}


def analysis_position(symbol: str, name: str, weight: float, rate: float) -> dict:
    return {
        "symbol": symbol,
        "name": name,
        "weight": weight,
        "evalAmount": 420000,
        "profitLoss": 70000,
        "profitLossRate": rate,
    }


SAMSUNG_POSITION = analysis_position("005930", "삼성전자", 42.0, 20.0)
HYNIX_POSITION = analysis_position("000660", "SK하이닉스", 30.0, -16.67)
POPULATED_ANALYSIS_DATA = {
    **PORTFOLIO_ANALYSIS_DATA,
    "positions": [SAMSUNG_POSITION, HYNIX_POSITION],
    "topGainer": SAMSUNG_POSITION,
    "topLoser": HYNIX_POSITION,
    "positionCount": 2,
}
NARRATIVE_PAYLOAD = {
    "overview": "상위 종목 비중이 높은 구성으로 확인됩니다.",
    "concentration_comment": "삼성전자에 쏠림이 두드러집니다.",
    "cash_comment": "현금 보유는 중간 수준입니다.",
    "performance_comment": "종목 간 성과 편차가 있습니다.",
    "caveats": ["업종이나 상관관계는 반영하지 않습니다."],
}


def populated_portfolio_tools(calls: list[str]):
    @tool
    def analyze_portfolio() -> dict:
        """서버에서 계산한 포트폴리오 집계를 조회한다."""
        calls.append("analyze_portfolio")
        return {"ok": True, "data": POPULATED_ANALYSIS_DATA}

    return [analyze_portfolio]


def forbid_agent_llm(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("포트폴리오 흐름은 agent LLM을 호출하면 안 된다")

    monkeypatch.setattr("app.graph.nodes.agent.get_llm", fail)


def portfolio_tools(calls: list[str]):
    @tool
    def get_account_balance() -> dict:
        """계좌 잔고를 조회한다."""
        calls.append("get_account_balance")
        return {"ok": True, "data": PORTFOLIO_BALANCE_DATA}

    @tool
    def get_holdings() -> dict:
        """보유 종목을 조회한다."""
        calls.append("get_holdings")
        return {"ok": True, "data": {"holdings": [PORTFOLIO_HOLDING]}}

    @tool
    def analyze_portfolio() -> dict:
        """서버에서 계산한 포트폴리오 집계를 조회한다."""
        calls.append("analyze_portfolio")
        return {"ok": True, "data": PORTFOLIO_ANALYSIS_DATA}

    return [get_account_balance, get_holdings, analyze_portfolio]


class FakeMCPSession:
    """langchain-mcp-adapters가 사용하는 ClientSession.call_tool만 흉내 낸다."""

    def __init__(self, payload: dict):
        self.payload = payload
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name, arguments, **kwargs):
        self.calls.append((name, arguments))
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(self.payload, ensure_ascii=False))],
            structuredContent=self.payload,
        )


def assert_tool_calls_are_answered(messages):
    """tool_calls 바로 뒤에 각 호출의 ToolMessage가 이어지는지 확인한다."""
    for index, message in enumerate(messages):
        if isinstance(message, AIMessage) and message.tool_calls:
            call_ids = {call["id"] for call in message.tool_calls}
            answers = messages[index + 1 : index + 1 + len(call_ids)]
            assert all(isinstance(answer, ToolMessage) for answer in answers)
            assert {answer.tool_call_id for answer in answers} == call_ids


@pytest.mark.parametrize(
    ("intent", "expected_tool", "expected_text"),
    [
        (
            PortfolioIntent(kind="BALANCE", origin_utterance="잔고 알려줘"),
            "get_account_balance",
            "예수금: 1,000,000원",
        ),
        (
            PortfolioIntent(
                kind="HOLDINGS", origin_utterance="삼성전자 몇 주야?", stock="삼성전자"
            ),
            "get_holdings",
            "보유 3주 · 매도 가능 2주",
        ),
        (
            PortfolioIntent(kind="ANALYSIS", origin_utterance="포트폴리오 분석해줘"),
            "analyze_portfolio",
            "현금 비중 20.0%",
        ),
    ],
    ids=["balance", "holdings", "analysis"],
)
async def test_portfolio_graph_calls_intent_tool_once_without_agent_llm(
    monkeypatch, intent, expected_tool, expected_text
):
    forbid_agent_llm(monkeypatch)
    calls: list[str] = []
    graph = build_graph(
        portfolio_tools(calls),
        router=portfolio_router,
        portfolio_guardrail=portfolio_guardrail_for(intent),
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content=intent.origin_utterance)], "iteration": 0},
        context=request_context(),
    )

    assert calls == [expected_tool]
    assert expected_text in result["messages"][-1].text
    assert_tool_calls_are_answered(result["messages"])


async def test_portfolio_turns_send_only_natural_history_to_education_llm(monkeypatch):
    fake = FakeLLM([{"in_scope": True, "answer": "PER은 주가수익비율입니다."}])
    monkeypatch.setattr("app.graph.nodes.agent.get_llm", lambda *a, **kw: fake)
    routes = iter(["portfolio", "portfolio", "finance_education"])
    intents = iter(
        [
            PortfolioIntent(kind="BALANCE", origin_utterance="잔고 알려줘"),
            PortfolioIntent(kind="ANALYSIS", origin_utterance="분석도 해줘"),
        ]
    )

    async def scripted_router(state):
        return {"route": next(routes)}

    async def scripted_guardrail(state):
        return {"portfolio_intent": next(intents)}

    calls: list[str] = []
    graph = build_graph(
        portfolio_tools(calls),
        InMemorySaver(),
        router=scripted_router,
        portfolio_guardrail=scripted_guardrail,
    )
    config = {"configurable": {"thread_id": "portfolio-thread"}}

    replies = []
    for utterance in ("잔고 알려줘", "분석도 해줘", "PER이 뭐야?"):
        result = await graph.ainvoke(
            {"messages": [HumanMessage(content=utterance)], "iteration": 0},
            config=config,
            context=request_context(),
        )
        replies.append(result["messages"][-1].text)

    assert calls == ["get_account_balance", "analyze_portfolio"]
    assert "예수금: 1,000,000원" in replies[0]
    assert "현금 비중 20.0%" in replies[1]
    assert replies[2] == "PER은 주가수익비율입니다."
    # 교육 모델에는 계좌 Tool 호출/결과를 보내지 않고 자연어 대화만 전달한다.
    [education_input] = fake.calls
    history = education_input[1:]
    assert [message.type for message in history] == ["human", "ai", "human", "ai", "human"]
    assert not any(isinstance(message, ToolMessage) for message in history)


async def test_unknown_portfolio_intent_stops_before_account_tool(monkeypatch):
    forbid_agent_llm(monkeypatch)
    calls: list[str] = []
    intent = PortfolioIntent(kind="UNKNOWN", origin_utterance="내 계좌 괜찮아?")
    graph = build_graph(
        portfolio_tools(calls),
        router=portfolio_router,
        portfolio_guardrail=portfolio_guardrail_for(intent),
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="내 계좌 괜찮아?")], "iteration": 0},
        context=request_context(),
    )

    assert "계좌 잔고, 보유 종목 또는 포트폴리오 분석" in result["messages"][-1].text
    assert calls == []
    assert not any(
        isinstance(message, AIMessage) and message.tool_calls for message in result["messages"]
    )


async def test_portfolio_analysis_appends_a_narrative_after_the_verified_figures(monkeypatch):
    forbid_agent_llm(monkeypatch)
    calls: list[str] = []
    captured: list = []

    class FakeNarrativeModel:
        async def ainvoke(self, messages):
            captured.append(messages)
            return NARRATIVE_PAYLOAD

    intent = PortfolioIntent(kind="ANALYSIS", origin_utterance="포트폴리오 분석해줘")
    graph = build_graph(
        populated_portfolio_tools(calls),
        router=portfolio_router,
        portfolio_guardrail=portfolio_guardrail_for(intent),
        portfolio_narrative=create_portfolio_narrative_node(FakeNarrativeModel()),
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="포트폴리오 분석해줘")], "iteration": 0},
        context=request_context(),
    )

    reply = result["messages"][-1].text
    assert calls == ["analyze_portfolio"]
    # 정성 설명을 붙여도 계좌 Tool은 한 번만 호출한다.
    assert len(captured) == 1
    assert reply.startswith("총 평가금액: 1,000,000원")
    assert "삼성전자(005930): 비중 42.0%" in reply
    assert "구성 요약" in reply
    assert "삼성전자에 쏠림이 두드러집니다." in reply
    assert "- 업종이나 상관관계는 반영하지 않습니다." in reply
    assert result["portfolio_error"] is None
    assert_tool_calls_are_answered(result["messages"])


async def test_portfolio_narrative_failure_still_shows_the_verified_figures(monkeypatch):
    forbid_agent_llm(monkeypatch)
    calls: list[str] = []

    class BrokenNarrativeModel:
        async def ainvoke(self, messages):
            # 계약을 벗어난 구조화 출력이다.
            return {"overview": "설명"}

    intent = PortfolioIntent(kind="ANALYSIS", origin_utterance="포트폴리오 분석해줘")
    graph = build_graph(
        populated_portfolio_tools(calls),
        router=portfolio_router,
        portfolio_guardrail=portfolio_guardrail_for(intent),
        portfolio_narrative=create_portfolio_narrative_node(BrokenNarrativeModel()),
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="포트폴리오 분석해줘")], "iteration": 0},
        context=request_context(),
    )

    reply = result["messages"][-1].text
    assert reply.startswith("총 평가금액: 1,000,000원")
    assert PORTFOLIO_ERROR_REPLIES["NARRATIVE_FAILED"] in reply
    assert result["portfolio_error"] == "NARRATIVE_FAILED"
    assert_tool_calls_are_answered(result["messages"])


async def test_portfolio_intent_failure_answers_without_reaching_an_account_tool(monkeypatch):
    """구조화 출력이 계약을 벗어나도 5xx가 아니라 안내 응답으로 끝나야 한다."""
    forbid_agent_llm(monkeypatch)
    calls: list[str] = []

    async def failing_guardrail(state):
        PortfolioIntent.model_validate({"kind": "PROFIT", "origin_utterance": "음"})

    graph = build_graph(
        portfolio_tools(calls),
        router=portfolio_router,
        portfolio_guardrail=failing_guardrail,
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="내 계좌 어때?")], "iteration": 0},
        context=request_context(),
    )

    assert result["messages"][-1].text == PORTFOLIO_ERROR_REPLIES["INTENT_FAILED"]
    assert result["portfolio_error"] == "INTENT_FAILED"
    assert calls == []
    assert not any(
        isinstance(message, AIMessage) and message.tool_calls for message in result["messages"]
    )


async def test_portfolio_graph_fails_closed_when_intent_tool_is_not_loaded(monkeypatch):
    forbid_agent_llm(monkeypatch)
    intent = PortfolioIntent(kind="BALANCE", origin_utterance="잔고 알려줘")
    graph = build_graph(
        router=portfolio_router,
        portfolio_guardrail=portfolio_guardrail_for(intent),
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="잔고 알려줘")], "iteration": 0},
        context=request_context(),
    )

    assert result["messages"][-1].text == PORTFOLIO_ERROR_REPLIES["TOOL_REQUIRED"]
    assert_tool_calls_are_answered(result["messages"])


@pytest.mark.parametrize(
    ("payload", "expected_text"),
    [
        ({"ok": True, "data": {"holdings": [PORTFOLIO_HOLDING]}}, "삼성전자(005930)"),
        (
            {
                "ok": False,
                "error": {
                    "code": "AUTH_EXPIRED",
                    "message": "인증이 만료되었습니다. 잠시 후 다시 시도해 주세요.",
                    "retryable": True,
                },
            },
            "인증이 만료되었습니다. 잠시 후 다시 시도해 주세요.",
        ),
    ],
    ids=["success", "error-envelope"],
)
async def test_portfolio_graph_renders_mcp_adapter_tool_result(
    monkeypatch, payload, expected_text
):
    forbid_agent_llm(monkeypatch)
    session = FakeMCPSession(payload)
    holdings_tool = convert_mcp_tool_to_langchain_tool(
        session,
        MCPTool(
            name="get_holdings",
            description="보유 종목을 조회한다.",
            inputSchema={"type": "object", "properties": {}},
        ),
    )
    intent = PortfolioIntent(kind="HOLDINGS", origin_utterance="보유 종목 알려줘")
    graph = build_graph(
        [holdings_tool],
        router=portfolio_router,
        portfolio_guardrail=portfolio_guardrail_for(intent),
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="보유 종목 알려줘")], "iteration": 0},
        context=request_context(),
    )

    assert session.calls == [("get_holdings", {})]
    # adapter는 MCP TextContent를 문자열이 아닌 텍스트 블록 목록으로 전달한다.
    assert isinstance(result["messages"][-2].content, list)
    assert expected_text in result["messages"][-1].text


def order_search_tool(calls: list[str] | None = None):
    """주문 경로에서 코드가 부르는 search_stock을 흉내 낸다."""

    @tool
    def search_stock(query: str, limit: int = 5) -> dict:
        """종목명으로 종목코드를 찾는다."""
        if calls is not None:
            calls.append(query)
        table = {
            "삼성전자": [{"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}],
            "삼성": [
                {"symbol": "005930", "name": "삼성전자", "market": "KOSPI"},
                {"symbol": "005935", "name": "삼성전자우", "market": "KOSPI"},
            ],
        }
        return {"ok": True, "data": {"results": table.get(query, [])}}

    return search_stock


def draft_tool(captured: dict | None = None, *, approval_id: str = "approval-1"):
    """인자를 기록하는 create_order_draft 대역."""

    @tool
    def create_order_draft(
        symbol: str,
        side: Literal["BUY", "SELL"],
        qty: int | None = None,
        full_sell: bool = False,
        order_type: Literal["LIMIT", "MARKET"] = "LIMIT",
        price: int | None = None,
        origin_utterance: str = "",
    ) -> dict:
        """주문 승인안을 만든다."""
        if captured is not None:
            captured.update(
                {
                    "symbol": symbol,
                    "side": side,
                    "qty": qty,
                    "full_sell": full_sell,
                    "order_type": order_type,
                    "price": price,
                    "origin_utterance": origin_utterance,
                }
            )
        return {
            "ok": True,
            "data": {
                "approvalId": approval_id,
                "env": "demo",
                "symbol": symbol,
                "name": "삼성전자",
                "side": side,
                "qty": qty if qty is not None else 3,
                "orderType": order_type,
                "price": price,
                "estimatedAmount": 1000,
                "expiresAt": "2026-09-07T12:03:00+09:00",
            },
        }

    return create_order_draft


async def run_order_graph(monkeypatch, intent, tools, utterance=None):
    """agent LLM 없이 주문 그래프를 끝까지 실행한다."""
    forbid_agent_llm(monkeypatch)
    text = utterance or intent.origin_utterance
    graph = build_graph(
        tools,
        router=order_router,
        order_guardrail=guardrail_for(intent),
    )
    return await graph.ainvoke(
        {"messages": [HumanMessage(content=text)], "iteration": 0, "approval": None},
        context=request_context(),
    )


async def test_create_order_resolves_stock_and_drafts_without_any_agent_llm(monkeypatch):
    searched: list[str] = []
    captured: dict = {}
    utterance = "삼성전자 1주를 1000원에 매수해줘"

    result = await run_order_graph(
        monkeypatch,
        OrderIntent(
            kind="CREATE",
            origin_utterance=utterance,
            stock="삼성전자",
            side="BUY",
            quantity=1,
            order_type="LIMIT",
            price=1000,
        ),
        [order_search_tool(searched), draft_tool(captured)],
    )

    # 종목 확정과 승인안 생성 모두 코드가 하므로 agent LLM은 한 번도 호출되지 않는다.
    assert searched == ["삼성전자"]
    assert captured == {
        "symbol": "005930",
        "side": "BUY",
        "qty": 1,
        "full_sell": False,
        "order_type": "LIMIT",
        "price": 1000,
        "origin_utterance": utterance,
    }
    assert result["approval"].approval_id == "approval-1"
    assert result["messages"][-1].text == (
        "삼성전자 1주를 1,000원 지정가로 매수하는 주문을 준비했습니다. "
        "내용을 확인한 뒤 승인해 주세요."
    )
    assert_tool_calls_are_answered(result["messages"])


async def test_user_supplied_symbol_skips_the_search_call(monkeypatch):
    searched: list[str] = []

    result = await run_order_graph(
        monkeypatch,
        OrderIntent(
            kind="CREATE",
            origin_utterance="005930 1주 시장가로 사줘",
            symbol="005930",
            side="BUY",
            quantity=1,
            order_type="MARKET",
        ),
        [order_search_tool(searched), draft_tool(approval_id="approval-symbol")],
    )

    assert searched == []
    assert result["approval"].approval_id == "approval-symbol"
    assert result["order_resolved_stock"].source == "USER_SYMBOL"


async def test_ambiguous_stock_asks_the_user_instead_of_drafting(monkeypatch):
    captured: dict = {}

    result = await run_order_graph(
        monkeypatch,
        OrderIntent(
            kind="CREATE",
            origin_utterance="삼성 1주 시장가로 사줘",
            stock="삼성",
            side="BUY",
            quantity=1,
            order_type="MARKET",
        ),
        [order_search_tool(), draft_tool(captured)],
    )

    reply = result["messages"][-1].text
    # 임의로 하나를 고르면 요청하지 않은 종목을 주문하게 된다.
    assert captured == {}
    assert result.get("approval") is None
    assert result["order_identification_status"] == "AMBIGUOUS"
    assert "어느 종목으로 주문할지" in reply
    assert "- 삼성전자(005930)" in reply
    assert "- 삼성전자우(005935)" in reply
    assert_tool_calls_are_answered(result["messages"])


async def test_unknown_stock_name_is_reported_without_drafting(monkeypatch):
    captured: dict = {}

    result = await run_order_graph(
        monkeypatch,
        OrderIntent(
            kind="CREATE",
            origin_utterance="없는종목 1주 시장가로 사줘",
            stock="없는종목",
            side="BUY",
            quantity=1,
            order_type="MARKET",
        ),
        [order_search_tool(), draft_tool(captured)],
    )

    assert captured == {}
    assert result["order_identification_status"] == "NOT_FOUND"
    assert "일치하는 종목을 찾지 못했습니다" in result["messages"][-1].text
    assert result.get("approval") is None


async def test_failed_order_draft_reports_the_tool_error_without_an_agent_llm(monkeypatch):
    @tool
    def create_order_draft(
        symbol: str,
        side: Literal["BUY", "SELL"],
        qty: int | None = None,
        full_sell: bool = False,
        order_type: Literal["LIMIT", "MARKET"] = "LIMIT",
        price: int | None = None,
        origin_utterance: str = "",
    ) -> dict:
        """주문 승인안을 만든다."""
        return {
            "ok": False,
            "error": {
                "code": "INSUFFICIENT_FUNDS",
                "message": "주문 가능 금액이 부족합니다.",
            },
        }

    result = await run_order_graph(
        monkeypatch,
        OrderIntent(
            kind="CREATE",
            origin_utterance="삼성전자 10주 매수해줘",
            stock="삼성전자",
            side="BUY",
            quantity=10,
            order_type="MARKET",
        ),
        [order_search_tool(), create_order_draft],
    )

    assert result.get("approval") is None
    # MCP가 만든 안전한 문구를 LLM 재호출 없이 그대로 전달한다.
    assert result["messages"][-1].text == "주문 가능 금액이 부족합니다."
    assert_tool_calls_are_answered(result["messages"])


async def test_full_sell_uses_flag_without_all_qty_and_captures_approval(monkeypatch):
    captured: dict = {}
    utterance = "삼성전자 전량 1000원에 매도해줘"

    result = await run_order_graph(
        monkeypatch,
        OrderIntent(
            kind="CREATE",
            origin_utterance=utterance,
            stock="삼성전자",
            side="SELL",
            quantity="ALL",
            order_type="LIMIT",
            price=1000,
        ),
        [order_search_tool(), draft_tool(captured, approval_id="approval-full-sell")],
    )

    # 매도 수량은 Tool이 sellableQty로 확정하므로 qty를 보내지 않는다.
    assert captured == {
        "symbol": "005930",
        "side": "SELL",
        "qty": None,
        "full_sell": True,
        "order_type": "LIMIT",
        "price": 1000,
        "origin_utterance": utterance,
    }
    assert result["approval"].approval_id == "approval-full-sell"
    assert_tool_calls_are_answered(result["messages"])


async def test_order_agent_binds_tools_for_structured_intent(monkeypatch):
    @tool
    def create_order_draft(symbol: str) -> dict:
        """주문 승인안을 만든다."""
        return {"ok": True, "data": {"symbol": symbol}}

    @tool
    def get_order_history() -> dict:
        """주문 내역을 조회한다."""
        return {"ok": True, "data": {"orders": []}}

    fake = FakeLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_order_history",
                        "args": {},
                        "id": "call-history",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="주문 내역이 없습니다."),
        ]
    )
    monkeypatch.setattr("app.graph.nodes.agent.get_llm", lambda *a, **kw: fake)

    graph = build_graph(
        [create_order_draft, get_order_history],
        router=order_router,
        order_guardrail=guardrail_for(
            OrderIntent(
                kind="HISTORY",
                origin_utterance="오늘 주문 내역 보여줘",
            )
        ),
    )
    result = await graph.ainvoke(
        {
            "messages": [HumanMessage(content="오늘 주문 내역 보여줘")],
            "iteration": 0,
            "order_intent": OrderIntent(
                kind="HISTORY",
                origin_utterance="오늘 주문 내역 보여줘",
            ),
        },
        context=request_context(),
    )

    assert fake.bound_tool_names == ["get_order_history"]
    assert result["messages"][-1].text == "주문 내역이 없습니다."
    assert len(fake.calls) == 2


async def test_checkpointer_keeps_thread_history(monkeypatch):
    monkeypatch.setattr("app.graph.nodes.agent.get_llm", lambda *a, **kw: FakeLLM())

    graph = build_graph(checkpointer=InMemorySaver(), router=general_router)
    config = {"configurable": {"thread_id": "t1"}}

    first_input = {"messages": [HumanMessage(content="첫 번째")], "iteration": 0}
    await graph.ainvoke(first_input, config=config, context=request_context())
    second = await graph.ainvoke(
        {"messages": [HumanMessage(content="두 번째")], "iteration": 0},
        config=config,
        context=request_context(),
    )

    assert len(second["messages"]) == 4
