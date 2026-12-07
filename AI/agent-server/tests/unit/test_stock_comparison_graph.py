"""두 종목 비교·비슷한 종목 LangGraph 연결 테스트."""

from typing import Any, Literal

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

from app.config import get_settings
from app.graph.builder import build_graph
from app.graph.nodes.reply_source import is_fixed_reply
from app.graph.nodes.stock_comparison import (
    StockPeerCandidates,
    create_stock_peer_candidates_node,
)
from app.graph.nodes.stock_error import STOCK_ANALYSIS_ERROR_REPLIES
from app.graph.nodes.stock_identification import create_stock_analysis_intent_node
from app.graph.state import GraphState, RequestContext, StockAnalysisIntent

STOCKS = {
    "005930": {"name": "삼성전자", "sector": "전기·전자", "price": 75000, "cap": 4470000},
    "000660": {"name": "SK하이닉스", "sector": "전기·전자", "price": 180000, "cap": 1310000},
    "066570": {"name": "LG전자", "sector": "전기·전자", "price": 95000, "cap": 155000},
    "009150": {"name": "삼성전기", "sector": "전기·전자", "price": 140000, "cap": 104000},
    "035420": {"name": "NAVER", "sector": "서비스업", "price": 210000, "cap": 340000},
}
NAME_TO_SYMBOL = {stock["name"]: symbol for symbol, stock in STOCKS.items()}


async def stock_router(state: GraphState) -> dict[str, str]:
    return {"route": "stock_analysis"}


def request_context() -> RequestContext:
    return RequestContext(user_id="u1", env="demo", trace_id="trace-compare")


def run_config() -> dict[str, Any]:
    # 운영과 같은 재귀 한도에서 비슷한 종목의 두 번 검색·조회가 끝나는지 확인한다.
    return {"recursion_limit": get_settings().recursion_limit}


def quote_data(symbol: str) -> dict[str, Any]:
    stock = STOCKS[symbol]
    return {
        "symbol": symbol,
        "name": stock["name"],
        "market": "KOSPI",
        "sector": stock["sector"],
        "price": stock["price"],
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
        "marketCap": stock["cap"],
        "sharesOutstanding": 5969782550,
        "isHalted": False,
        "isAdminIssue": False,
        "asOf": "2026-09-16T10:00:00+09:00",
    }


def history_data(symbol: str, period: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "name": STOCKS[symbol]["name"],
        "period": period,
        "from": "2026-08-16",
        "to": "2026-09-16",
        "dataPoints": 21,
        "startPrice": 68000,
        "endPrice": 75000,
        "change": 7000,
        "changeRate": 10.29,
        "high": 78000,
        "highDate": "2026-09-10",
        "low": 65000,
        "lowDate": "2026-08-20",
        "avgVolume": 11000000,
        "volumeTrend": "증가",
        "trend": "상승",
        "volatility": 1.85,
    }


def opinion_data(symbol: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "name": STOCKS[symbol]["name"],
        "currentPrice": STOCKS[symbol]["price"],
        "opinionCount": 2,
        "returned": 2,
        "consensus": {"매수": 2},
        "opinions": [
            {
                "date": "2026-09-01",
                "brokerage": "오래된증권",
                "opinion": "BUY",
                "opinionLabel": "매수",
                "targetPrice": 80000,
                "gapRate": 6.0,
            },
            {
                "date": "2026-09-15",
                "brokerage": "한국증권",
                "opinion": "BUY",
                "opinionLabel": "매수",
                "targetPrice": 90000,
                "gapRate": 20.0,
            },
        ],
        "asOf": "2026-09-16T10:00:00+09:00",
    }


class FakeTools:
    """종목 테이블로 응답하는 MCP Tool 대역. 호출 순서를 기록한다."""

    def __init__(self, *, failing: dict[str, set[str]] | None = None):
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.failing = failing or {}

    def _fail(self, name: str, symbol: str) -> dict[str, Any] | None:
        if symbol in self.failing.get(name, set()):
            return {
                "ok": False,
                "error": {
                    "code": "RATE_LIMITED",
                    "message": "요청이 많아 잠시 후 다시 시도해 주세요.",
                    "retryable": True,
                },
            }
        return None

    def build(self) -> list[Any]:
        @tool
        def search_stock(query: str, limit: int) -> dict:
            """종목명을 검색한다."""
            self.calls.append(("search_stock", {"query": query, "limit": limit}))
            if query == "삼성":
                symbols = ["005930", "009150"]
            elif query in STOCKS:
                symbols = [query]
            else:
                symbols = [NAME_TO_SYMBOL[query]] if query in NAME_TO_SYMBOL else []
            results = [
                {"symbol": symbol, "name": STOCKS[symbol]["name"], "market": "KOSPI"}
                for symbol in symbols
            ]
            return {"ok": True, "data": {"results": results}}

        @tool
        def get_stock_quote(symbol: str) -> dict:
            """현재 시세와 기본정보를 조회한다."""
            self.calls.append(("get_stock_quote", {"symbol": symbol}))
            return self._fail("get_stock_quote", symbol) or {
                "ok": True,
                "data": quote_data(symbol),
            }

        @tool
        def get_price_history(symbol: str, period: Literal["1W", "1M", "3M", "1Y"]) -> dict:
            """기간 시세를 조회한다."""
            self.calls.append(("get_price_history", {"symbol": symbol, "period": period}))
            return self._fail("get_price_history", symbol) or {
                "ok": True,
                "data": history_data(symbol, period),
            }

        @tool
        def get_investment_opinion(symbol: str, days: int, limit: int) -> dict:
            """증권사 투자의견을 조회한다."""
            self.calls.append(
                ("get_investment_opinion", {"symbol": symbol, "days": days, "limit": limit})
            )
            return self._fail("get_investment_opinion", symbol) or {
                "ok": True,
                "data": opinion_data(symbol),
            }

        return [search_stock, get_stock_quote, get_price_history, get_investment_opinion]

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


class FakeModel:
    def __init__(self, response: Any = None, *, error: Exception | None = None):
        self.response = response
        self.error = error
        self.calls = 0

    async def ainvoke(self, messages: Any) -> Any:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.response


def intent_node(**values: Any):
    values.setdefault("origin_utterance", "요청")
    return create_stock_analysis_intent_node(
        FakeModel(StockAnalysisIntent.model_validate(values))
    )


async def forbidden_prompt(state: GraphState) -> GraphState:
    raise AssertionError("비교·비슷한 종목 요청은 정성 설명 모델을 호출하면 안 됩니다.")


async def forbidden_peers(state: GraphState) -> GraphState:
    raise AssertionError("비슷한 종목 요청이 아니면 후보 모델을 호출하면 안 됩니다.")


def assert_tool_calls_are_answered(messages: list[Any]) -> None:
    for index, message in enumerate(messages):
        if isinstance(message, AIMessage) and message.tool_calls:
            call_ids = {call["id"] for call in message.tool_calls}
            answers = messages[index + 1 : index + 1 + len(call_ids)]
            assert all(isinstance(answer, ToolMessage) for answer in answers)
            assert {answer.tool_call_id for answer in answers} == call_ids


async def run(
    fake: FakeTools,
    utterance: str,
    *,
    stock_intent: Any,
    stock_peers: Any = forbidden_peers,
) -> dict[str, Any]:
    graph = build_graph(
        fake.build(),
        router=stock_router,
        stock_intent=stock_intent,
        stock_prompt=forbidden_prompt,
        stock_peers=stock_peers,
    )
    return await graph.ainvoke(
        {"messages": [HumanMessage(content=utterance)]},
        config=run_config(),  # type: ignore[arg-type]
        context=request_context(),
    )


# --- 두 종목 비교 -------------------------------------------------------------


async def test_compare_searches_both_and_renders_side_by_side() -> None:
    fake = FakeTools()

    result = await run(
        fake,
        "삼성전자랑 SK하이닉스 비교해줘",
        stock_intent=intent_node(mode="COMPARE", stock="삼성전자", compare_stock="SK하이닉스"),
    )

    # ToolNode는 한 메시지의 호출을 병렬로 실행하므로 실행 순서는 보장되지 않는다.
    # 사용자가 말한 순서는 실행 기록이 아니라 호출 계획(AIMessage)에서 확인한다.
    search_plan = next(
        message
        for message in result["messages"]
        if isinstance(message, AIMessage) and message.tool_calls
    )
    assert [call["args"] for call in search_plan.tool_calls] == [
        {"query": "삼성전자", "limit": 5},
        {"query": "SK하이닉스", "limit": 5},
    ]
    assert sorted(fake.calls[:2], key=str) == sorted(
        [
            ("search_stock", {"query": "삼성전자", "limit": 5}),
            ("search_stock", {"query": "SK하이닉스", "limit": 5}),
        ],
        key=str,
    )
    assert sorted(fake.calls[2:], key=str) == sorted(
        [
            ("get_stock_quote", {"symbol": "005930"}),
            ("get_price_history", {"symbol": "005930", "period": "1M"}),
            ("get_investment_opinion", {"symbol": "005930", "days": 90, "limit": 10}),
            ("get_stock_quote", {"symbol": "000660"}),
            ("get_price_history", {"symbol": "000660", "period": "1M"}),
            ("get_investment_opinion", {"symbol": "000660", "days": 90, "limit": 10}),
        ],
        key=str,
    )
    reply_message = result["messages"][-1]
    reply = reply_message.text
    assert is_fixed_reply(reply_message)
    assert reply.startswith("**삼성전자(005930) vs SK하이닉스(000660) 비교**")
    assert "- 현재가: 삼성전자 75,000원 / SK하이닉스 180,000원" in reply
    assert "- 시가총액: 삼성전자 4,470,000억원 / SK하이닉스 1,310,000억원" in reply
    assert "**기간 추세 (한 달)**" in reply
    assert "- 서버 판정: 삼성전자 가격 상승 · 거래량 증가 / SK하이닉스 가격 상승" in reply
    # 목록 순서와 무관하게 날짜가 가장 늦은 의견을 최근 의견으로 보인다.
    assert "삼성전자 2026-09-15 한국증권 매수, 목표주가 90,000원" in reply
    assert "어느 종목이 더 낫다는 판단이 아닙니다" in reply
    assert result["stock_analysis_narrative"] is None
    assert_tool_calls_are_answered(result["messages"])


async def test_compare_marks_failed_values_per_stock() -> None:
    fake = FakeTools(failing={"get_stock_quote": {"000660"}})

    result = await run(
        fake,
        "삼성전자랑 000660 현재가 비교",
        stock_intent=intent_node(
            mode="COMPARE",
            stock="삼성전자",
            compare_symbol="000660",
            aspects=("QUOTE_PRICE",),
        ),
    )

    # 코드만 말한 종목도 검색해 종목명을 채운다.
    assert ("search_stock", {"query": "000660", "limit": 5}) in fake.calls
    reply = result["messages"][-1].text
    assert "- 현재가: 삼성전자 75,000원 / SK하이닉스 확인 불가" in reply
    assert "PER·PBR" not in reply
    assert "기간 추세" not in reply
    assert "- SK하이닉스 · 현재 시세·기본정보: 요청이 많아 잠시 후 다시 시도해 주세요." in reply


async def test_compare_with_ambiguous_name_asks_back_without_data_calls() -> None:
    fake = FakeTools()

    result = await run(
        fake,
        "삼성이랑 SK하이닉스 비교",
        stock_intent=intent_node(mode="COMPARE", stock="삼성", compare_stock="SK하이닉스"),
    )

    assert fake.names() == ["search_stock", "search_stock"]
    reply = result["messages"][-1].text
    assert reply.startswith("비교할 종목을 확정하지 못했습니다.")
    assert "- '삼성': 여러 종목이 검색되었습니다." in reply
    assert "  - 삼성전기 (009150 · KOSPI)" in reply


async def test_compare_same_stock_twice_asks_for_different_stock() -> None:
    fake = FakeTools()

    result = await run(
        fake,
        "삼성전자랑 005930 비교",
        stock_intent=intent_node(mode="COMPARE", stock="삼성전자", compare_symbol="005930"),
    )

    assert fake.names() == ["search_stock", "search_stock"]
    assert result["messages"][-1].text == (
        "두 종목이 같은 종목(삼성전자 · 005930)입니다. 서로 다른 두 종목을 말씀해 주세요."
    )


async def test_compare_more_than_two_stocks_is_declined_without_tools() -> None:
    fake = FakeTools()

    result = await run(
        fake,
        "삼성전자, SK하이닉스, LG전자 비교",
        stock_intent=intent_node(
            mode="COMPARE",
            stock="삼성전자",
            compare_stock="SK하이닉스",
            too_many_targets=True,
        ),
    )

    assert fake.calls == []
    assert "두 종목까지 비교할 수 있습니다" in result["messages"][-1].text


async def test_compare_without_second_stock_asks_for_it() -> None:
    fake = FakeTools()

    result = await run(
        fake,
        "삼성전자 비교해줘",
        stock_intent=intent_node(mode="COMPARE", stock="삼성전자"),
    )

    assert fake.calls == []
    assert result["messages"][-1].text == (
        "종목 비교를 위해 다음 정보를 말씀해 주세요: 비교할 두 번째 종목명 또는 종목코드"
    )


# --- 비슷한 종목 --------------------------------------------------------------


async def test_similar_shows_only_same_sector_peers_verified_by_tools() -> None:
    fake = FakeTools(failing={"get_stock_quote": {"009150"}})
    peers = FakeModel(
        StockPeerCandidates(names=["LG전자", "없는전자", "NAVER", "SK하이닉스", "삼성전기"])
    )

    result = await run(
        fake,
        "삼성전자랑 비슷한 종목 알려줘",
        stock_intent=intent_node(mode="SIMILAR", stock="삼성전자"),
        stock_peers=create_stock_peer_candidates_node(peers),
    )

    assert peers.calls == 1
    searches = [args["query"] for name, args in fake.calls if name == "search_stock"]
    # 기준 종목을 먼저 확정한 뒤 후보를 한 번에 검색한다. 후보끼리는 병렬이라 순서가 없다.
    assert searches[0] == "삼성전자"
    assert sorted(searches[1:]) == sorted(["LG전자", "없는전자", "NAVER", "SK하이닉스", "삼성전기"])
    quotes = {args["symbol"] for name, args in fake.calls if name == "get_stock_quote"}
    # 검색으로 확정되지 않은 후보는 시세를 조회하지 않는다.
    assert quotes == {"005930", "066570", "035420", "000660", "009150"}
    assert set(fake.names()) == {"search_stock", "get_stock_quote"}

    reply_message = result["messages"][-1]
    reply = reply_message.text
    assert is_fixed_reply(reply_message)
    assert reply.startswith("**삼성전자(005930) 기준 같은 업종 종목**")
    assert "- 기준 업종: 전기·전자" in reply
    assert "AI가 제안했고" in reply
    # 시가총액 큰 순으로 같은 업종만 보인다.
    assert "1. SK하이닉스(000660) · KOSPI" in reply
    assert "2. LG전자(066570) · KOSPI" in reply
    assert reply.index("1. SK하이닉스") < reply.index("2. LG전자")
    assert "NAVER" not in reply
    assert "없는전자" not in reply
    assert "삼성전기" not in reply
    assert "시세를 조회하지 못한 후보 1개는 업종을 확인할 수 없어 제외했습니다." in reply
    assert_tool_calls_are_answered(result["messages"])


async def test_similar_from_symbol_searches_symbol_to_get_name() -> None:
    fake = FakeTools()
    peers = FakeModel(StockPeerCandidates(names=["SK하이닉스"]))

    result = await run(
        fake,
        "005930이랑 비슷한 종목",
        stock_intent=intent_node(mode="SIMILAR", symbol="005930"),
        stock_peers=create_stock_peer_candidates_node(peers),
    )

    assert fake.calls[0] == ("search_stock", {"query": "005930", "limit": 5})
    assert "1. SK하이닉스(000660) · KOSPI" in result["messages"][-1].text


async def test_similar_without_resolved_peers_skips_quotes() -> None:
    fake = FakeTools()
    peers = FakeModel(StockPeerCandidates(names=["없는전자", "삼성전자"]))

    result = await run(
        fake,
        "삼성전자 경쟁사 알려줘",
        stock_intent=intent_node(mode="SIMILAR", stock="삼성전자"),
        stock_peers=create_stock_peer_candidates_node(peers),
    )

    assert fake.names() == ["search_stock", "search_stock"]
    reply = result["messages"][-1].text
    assert "같은 업종으로 확인된 종목을 찾지 못했습니다." in reply


async def test_similar_peer_model_failure_replies_without_data() -> None:
    fake = FakeTools()
    peers = FakeModel(error=RuntimeError("gms down"))

    result = await run(
        fake,
        "삼성전자랑 비슷한 종목",
        stock_intent=intent_node(mode="SIMILAR", stock="삼성전자"),
        stock_peers=create_stock_peer_candidates_node(peers),
    )

    assert fake.names() == ["search_stock"]
    assert result["messages"][-1].text == STOCK_ANALYSIS_ERROR_REPLIES["PEER_FAILED"]


async def test_similar_base_quote_failure_hides_all_peers() -> None:
    fake = FakeTools(failing={"get_stock_quote": {"005930"}})
    peers = FakeModel(StockPeerCandidates(names=["SK하이닉스"]))

    result = await run(
        fake,
        "삼성전자랑 비슷한 종목",
        stock_intent=intent_node(mode="SIMILAR", stock="삼성전자"),
        stock_peers=create_stock_peer_candidates_node(peers),
    )

    reply = result["messages"][-1].text
    assert "기준 종목의 시세를 조회하지 못해 업종을 확인할 수 없습니다." in reply
    assert "SK하이닉스(000660)" not in reply
