"""종목 분석 전용 LangGraph 연결 테스트."""

import json
from typing import Any, Literal

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langchain_mcp_adapters.tools import convert_mcp_tool_to_langchain_tool
from mcp.types import CallToolResult, TextContent
from mcp.types import Tool as MCPTool

from app.graph.builder import build_graph
from app.graph.nodes.stock_analysis_prompt import StockAnalysisPromptError
from app.graph.nodes.stock_error import STOCK_ANALYSIS_ERROR_REPLIES
from app.graph.state import (
    GraphState,
    RequestContext,
    ResolvedStock,
    StockAnalysisIntent,
    StockAnalysisNarrative,
)


async def stock_router(state: GraphState) -> dict[str, str]:
    return {"route": "stock_analysis"}


def request_context() -> RequestContext:
    return RequestContext(user_id="u1", env="demo", trace_id="trace-stock")


def quote_data(symbol: str = "005930") -> dict[str, Any]:
    return {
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
    }


def history_data(symbol: str = "005930", period: str = "3M") -> dict[str, Any]:
    return {
        "symbol": symbol,
        "name": "삼성전자",
        "period": period,
        "from": "2026-06-16",
        "to": "2026-09-16",
        "dataPoints": 14,
        "startPrice": 68000,
        "endPrice": 75000,
        "change": 7000,
        "changeRate": 10.29,
        "high": 78000,
        "highDate": "2026-09-10",
        "low": 65000,
        "lowDate": "2026-06-20",
        "avgVolume": 11000000,
        "volumeTrend": "증가",
        "trend": "상승",
        "volatility": 1.85,
    }


def opinion_data(symbol: str = "005930") -> dict[str, Any]:
    return {
        "symbol": symbol,
        "name": "삼성전자",
        "currentPrice": 75000,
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
                "targetPrice": 90000,
                "gapRate": 20.0,
            }
        ],
        "asOf": "2026-09-16T10:00:00+09:00",
    }


def full_name_intent_update() -> GraphState:
    return {
        "stock_analysis_intent": StockAnalysisIntent(
            origin_utterance="삼성전자 세 달 종목 분석해줘",
            stock="삼성전자",
            aspects=("QUOTE_BASIC", "TREND", "OPINION"),
            period="3M",
        ),
        "stock_analysis_missing_slots": (),
        "stock_identification_status": "SEARCH_REQUIRED",
        "stock_search_candidates": (),
        "resolved_stock": None,
        "stock_identification_error": None,
        "stock_analysis_error": None,
        "stock_quote_result": None,
        "stock_price_history_result": None,
        "stock_investment_opinion_result": None,
        "stock_tool_errors": (),
        "stock_analysis_narrative": None,
    }


def explicit_quote_intent_update() -> GraphState:
    return {
        "stock_analysis_intent": StockAnalysisIntent(
            origin_utterance="005930 현재가",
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


def price_only_intent_update() -> GraphState:
    return {
        "stock_analysis_intent": StockAnalysisIntent(
            origin_utterance="삼성전자 주식을 살까 하는데 지금 가격 얼마야?",
            symbol="005930",
            aspects=("QUOTE_PRICE",),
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


def assert_tool_calls_are_answered(messages: list[Any]) -> None:
    for index, message in enumerate(messages):
        if isinstance(message, AIMessage) and message.tool_calls:
            call_ids = {call["id"] for call in message.tool_calls}
            answers = messages[index + 1 : index + 1 + len(call_ids)]
            assert all(isinstance(answer, ToolMessage) for answer in answers)
            assert {answer.tool_call_id for answer in answers} == call_ids


class FakeMCPSession:
    """실제 MCP adapter의 TextContent 전달 형태를 재현한다."""

    def __init__(self, responses: dict[str, dict[str, Any]]):
        self.responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        **kwargs: Any,
    ) -> CallToolResult:
        self.calls.append((name, arguments))
        payload = self.responses[name]
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
            structuredContent=payload,
        )


async def test_full_stock_graph_searches_name_calls_requested_tools_and_renders() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    @tool
    def search_stock(query: str, limit: int) -> dict:
        """종목명을 검색한다."""
        calls.append(("search_stock", {"query": query, "limit": limit}))
        return {
            "ok": True,
            "data": {
                "results": [
                    {"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}
                ]
            },
        }

    @tool
    def get_stock_quote(symbol: str) -> dict:
        """현재 시세와 기본정보를 조회한다."""
        calls.append(("get_stock_quote", {"symbol": symbol}))
        return {"ok": True, "data": quote_data(symbol)}

    @tool
    def get_price_history(
        symbol: str,
        period: Literal["1W", "1M", "3M", "1Y"],
    ) -> dict:
        """기간 시세를 조회한다."""
        calls.append(("get_price_history", {"symbol": symbol, "period": period}))
        return {"ok": True, "data": history_data(symbol, period)}

    @tool
    def get_investment_opinion(symbol: str, days: int, limit: int) -> dict:
        """증권사 투자의견을 조회한다."""
        calls.append(
            (
                "get_investment_opinion",
                {"symbol": symbol, "days": days, "limit": limit},
            )
        )
        return {"ok": True, "data": opinion_data(symbol)}

    async def fixed_intent(state: GraphState) -> GraphState:
        return full_name_intent_update()

    async def fixed_prompt(state: GraphState) -> dict[str, StockAnalysisNarrative]:
        assert state.get("stock_quote_result") is not None
        assert state.get("stock_price_history_result") is not None
        assert state.get("stock_investment_opinion_result") is not None
        return {
            "stock_analysis_narrative": StockAnalysisNarrative(
                overview="검증된 세 분석 항목을 요약했습니다.",
                quote_comment="거래 상태와 업종 정보를 확인했습니다.",
                trend_comment="가격 추세는 상승이고 거래량 추세는 증가입니다.",
                opinion_comment="한국증권의 증권사 의견은 매수입니다.",
                caveats=("조회 정보는 변동될 수 있으며 투자 판단을 대신하지 않습니다.",),
            )
        }

    graph = build_graph(
        [search_stock, get_stock_quote, get_price_history, get_investment_opinion],
        router=stock_router,
        stock_intent=fixed_intent,
        stock_prompt=fixed_prompt,
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 세 달 종목 분석해줘")]},
        context=request_context(),
    )

    assert calls[0] == ("search_stock", {"query": "삼성전자", "limit": 5})
    assert set(name for name, _ in calls[1:]) == {
        "get_stock_quote",
        "get_price_history",
        "get_investment_opinion",
    }
    assert ("get_stock_quote", {"symbol": "005930"}) in calls
    assert ("get_price_history", {"symbol": "005930", "period": "3M"}) in calls
    assert (
        "get_investment_opinion",
        {"symbol": "005930", "days": 90, "limit": 10},
    ) in calls
    reply = result["messages"][-1].text
    assert "삼성전자(005930) 종목 분석" in reply
    assert "현재가: 75,000원" in reply
    assert "기간 등락: +7,000원 (+10.29%)" in reply
    assert "2026-09-15 · 한국증권" in reply
    assert "목표주가: 90,000원" in reply
    assert_tool_calls_are_answered(result["messages"])


async def test_price_only_request_skips_narrative_and_renders_concisely() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    @tool
    def get_stock_quote(symbol: str) -> dict:
        """현재 시세와 기본정보를 조회한다."""
        calls.append(("get_stock_quote", {"symbol": symbol}))
        return {"ok": True, "data": quote_data(symbol)}

    async def fixed_intent(state: GraphState) -> GraphState:
        return price_only_intent_update()

    async def forbidden_prompt(state: GraphState) -> GraphState:
        raise AssertionError("단순 현재가 요청은 정성 분석 모델을 호출하면 안 됩니다.")

    graph = build_graph(
        [get_stock_quote],
        router=stock_router,
        stock_intent=fixed_intent,
        stock_prompt=forbidden_prompt,
    )

    result = await graph.ainvoke(
        {
            "messages": [
                HumanMessage(content="삼성전자 주식을 살까 하는데 지금 가격 얼마야?")
            ]
        },
        context=request_context(),
    )

    assert calls == [("get_stock_quote", {"symbol": "005930"})]
    assert result["stock_analysis_narrative"] is None
    assert result["messages"][-1].text == (
        "삼성전자(005930)의 현재가는 75,000원입니다.\n"
        "전일 대비 +1,000원 (+1.35%)입니다.\n"
        "기준 시각: 2026-09-16 10:00 KST"
    )
    assert_tool_calls_are_answered(result["messages"])


async def test_missing_stock_slots_stop_before_tools_and_prompt() -> None:
    calls: list[str] = []

    @tool
    def search_stock(query: str, limit: int) -> dict:
        """종목명을 검색한다."""
        calls.append(query)
        return {"ok": True, "data": {"results": []}}

    async def missing_intent(state: GraphState) -> GraphState:
        return {
            "stock_analysis_intent": StockAnalysisIntent(
                origin_utterance="분석해줘",
                aspects=(),
            ),
            "stock_analysis_missing_slots": ("target", "aspects"),
            "stock_identification_status": "UNRESOLVED",
            "stock_search_candidates": (),
            "resolved_stock": None,
            "stock_analysis_error": None,
            "stock_tool_errors": (),
            "stock_analysis_narrative": None,
        }

    async def forbidden_prompt(state: GraphState) -> GraphState:
        raise AssertionError("누락 슬롯이 있으면 Prompt를 호출하면 안 됩니다.")

    graph = build_graph(
        [search_stock],
        router=stock_router,
        stock_intent=missing_intent,
        stock_prompt=forbidden_prompt,
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="분석해줘")]},
        context=request_context(),
    )

    assert "종목명 또는 육 자리 종목코드" in result["messages"][-1].text
    assert "확인할 항목" in result["messages"][-1].text
    assert calls == []


async def test_stock_graph_renders_mcp_adapter_text_blocks() -> None:
    session = FakeMCPSession(
        {
            "search_stock": {
                "ok": True,
                "data": {
                    "results": [
                        {
                            "symbol": "005930",
                            "name": "삼성전자",
                            "market": "KOSPI",
                        }
                    ]
                },
            },
            "get_stock_quote": {"ok": True, "data": quote_data()},
        }
    )
    search_tool = convert_mcp_tool_to_langchain_tool(
        session,
        MCPTool(
            name="search_stock",
            description="종목명을 검색한다.",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["query", "limit"],
            },
        ),
    )
    quote_tool = convert_mcp_tool_to_langchain_tool(
        session,
        MCPTool(
            name="get_stock_quote",
            description="현재 시세를 조회한다.",
            inputSchema={
                "type": "object",
                "properties": {"symbol": {"type": "string"}},
                "required": ["symbol"],
            },
        ),
    )

    async def quote_intent(state: GraphState) -> GraphState:
        update = full_name_intent_update()
        intent = update["stock_analysis_intent"]
        assert intent is not None
        update["stock_analysis_intent"] = intent.model_copy(
            update={"aspects": ("QUOTE_BASIC",), "period": None}
        )
        return update

    async def fixed_prompt(state: GraphState) -> dict[str, StockAnalysisNarrative]:
        return {
            "stock_analysis_narrative": StockAnalysisNarrative(
                overview="검증된 현재 시세입니다.",
                quote_comment="거래 상태를 확인했습니다.",
                caveats=("조회 정보는 투자 판단을 대신하지 않습니다.",),
            )
        }

    graph = build_graph(
        [search_tool, quote_tool],
        router=stock_router,
        stock_intent=quote_intent,
        stock_prompt=fixed_prompt,
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="삼성전자 현재가")]},
        context=request_context(),
    )

    assert session.calls == [
        ("search_stock", {"query": "삼성전자", "limit": 5}),
        ("get_stock_quote", {"symbol": "005930"}),
    ]
    tool_messages = [
        message for message in result["messages"] if isinstance(message, ToolMessage)
    ]
    assert all(isinstance(message.content, list) for message in tool_messages)
    assert "현재가: 75,000원" in result["messages"][-1].text


async def test_all_tool_failures_skip_prompt_and_render_each_error() -> None:
    @tool
    def get_stock_quote(symbol: str) -> dict:
        """현재 시세를 조회한다."""
        return {
            "ok": False,
            "error": {
                "code": "MARKET_CLOSED",
                "message": "현재 시세를 조회할 수 없습니다.",
                "retryable": False,
            },
        }

    async def fixed_intent(state: GraphState) -> GraphState:
        return explicit_quote_intent_update()

    async def forbidden_prompt(state: GraphState) -> GraphState:
        raise AssertionError("유효한 Tool 결과가 없으면 Prompt를 호출하면 안 됩니다.")

    graph = build_graph(
        [get_stock_quote],
        router=stock_router,
        stock_intent=fixed_intent,
        stock_prompt=forbidden_prompt,
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="005930 현재가")]},
        context=request_context(),
    )

    reply = result["messages"][-1].text
    assert "현재 시세·기본정보: 현재 시세를 조회할 수 없습니다." in reply
    assert "현재가:" not in reply
    assert result["stock_quote_result"] is None


async def test_prompt_failure_still_renders_valid_tool_result() -> None:
    @tool
    def get_stock_quote(symbol: str) -> dict:
        """현재 시세를 조회한다."""
        return {"ok": True, "data": quote_data(symbol)}

    async def fixed_intent(state: GraphState) -> GraphState:
        return explicit_quote_intent_update()

    async def failed_prompt(state: GraphState) -> GraphState:
        raise StockAnalysisPromptError("잘못된 모델 출력")

    graph = build_graph(
        [get_stock_quote],
        router=stock_router,
        stock_intent=fixed_intent,
        stock_prompt=failed_prompt,
    )

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="005930 현재가")]},
        context=request_context(),
    )

    reply = result["messages"][-1].text
    assert STOCK_ANALYSIS_ERROR_REPLIES["PROMPT_FAILED"] in reply
    assert "현재가: 75,000원" in reply
    assert result["stock_analysis_error"] == "PROMPT_FAILED"
