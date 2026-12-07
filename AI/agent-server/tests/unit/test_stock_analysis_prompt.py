"""종목 분석 정성 Prompt와 구조화 출력 노드 테스트."""

import json
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from app.graph.nodes.stock_analysis_prompt import (
    EMPTY_STOCK_ANALYSIS_OVERVIEW,
    StockAnalysisNarrativeDraft,
    StockAnalysisPromptError,
    build_stock_analysis_input,
    create_stock_analysis_prompt_node,
    stock_analysis_prompt_node,
)
from app.graph.state import (
    GraphState,
    ResolvedStock,
    StockAnalysisIntent,
    StockInvestmentOpinionResult,
    StockPriceHistoryResult,
    StockQuoteResult,
    StockSearchCandidate,
    StockToolError,
)
from app.prompts.stock_analysis import STOCK_ANALYSIS_NARRATIVE_PROMPT


class FakeStockAnalysisModel:
    def __init__(self, response: Any = None, error: Exception | None = None):
        self.response = response
        self.error = error
        self.calls: list[list[Any]] = []

    async def ainvoke(self, messages: list[Any]) -> Any:
        self.calls.append(messages)
        if self.error is not None:
            raise self.error
        return self.response


def quote_result(**overrides: Any) -> StockQuoteResult:
    values: dict[str, Any] = {
        "symbol": "005930",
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
    values.update(overrides)
    return StockQuoteResult.model_validate(values)


def history_result() -> StockPriceHistoryResult:
    return StockPriceHistoryResult.model_validate(
        {
            "symbol": "005930",
            "name": "삼성전자",
            "period": "3M",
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
    )


def opinion_result() -> StockInvestmentOpinionResult:
    return StockInvestmentOpinionResult.model_validate(
        {
            "symbol": "005930",
            "name": "삼성전자",
            "currentPrice": 75000,
            "opinionCount": 2,
            "returned": 2,
            "consensus": {"매수": 2},
            "opinions": [
                {
                    "date": "2026-09-15",
                    "brokerage": "한국증권",
                    "opinion": "BUY",
                    "opinionLabel": "매수",
                    "prevOpinion": "중립",
                    "targetPrice": 90000,
                    "gapRate": 20.0,
                },
                {
                    "date": "2026-09-10",
                    "brokerage": "미래증권",
                    "opinion": "BUY",
                    "opinionLabel": "매수",
                    "prevOpinion": None,
                    "targetPrice": 88000,
                    "gapRate": 17.33,
                },
            ],
            "asOf": "2026-09-16T10:00:00+09:00",
        }
    )


def analysis_state(*, with_results: bool = True) -> GraphState:
    state: GraphState = {
        "stock_analysis_intent": StockAnalysisIntent(
            origin_utterance="삼성전자 종목을 분석해 주세요",
            stock="삼성전자",
            aspects=("QUOTE_BASIC", "TREND", "OPINION"),
            period="3M",
        ),
        "stock_identification_status": "RESOLVED",
        "stock_search_candidates": (
            StockSearchCandidate(symbol="005930", name="삼성전자", market="KOSPI"),
        ),
        "resolved_stock": ResolvedStock(
            symbol="005930",
            name="삼성전자",
            market="KOSPI",
            source="SEARCH_RESULT",
        ),
        "stock_tool_errors": (),
    }
    if with_results:
        state.update(
            {
                "stock_quote_result": quote_result(),
                "stock_price_history_result": history_result(),
                "stock_investment_opinion_result": opinion_result(),
            }
        )
    return state


def valid_draft(**overrides: Any) -> StockAnalysisNarrativeDraft:
    values: dict[str, Any] = {
        "overview": "검증된 기본정보와 추세, 증권사 의견을 정성적으로 요약했습니다.",
        "quote_comment": "전기전자 업종이며 거래 정지나 관리종목 상태가 아닙니다.",
        "trend_comment": "제공된 기간의 가격 추세는 상승이고 거래량 추세는 증가입니다.",
        "opinion_comment": "한국증권과 미래증권의 증권사 의견은 매수로 제시되었습니다.",
        "caveats": ("조회 데이터는 변동될 수 있으며 투자 판단을 대신하지 않습니다.",),
    }
    values.update(overrides)
    return StockAnalysisNarrativeDraft.model_validate(values)


def test_prompt_forbids_numbers_calculation_forecasts_and_advice() -> None:
    assert "숫자, 날짜, 종목코드" in STOCK_ANALYSIS_NARRATIVE_PROMPT
    assert "새로 계산하지 마세요" in STOCK_ANALYSIS_NARRATIVE_PROMPT
    assert "향후 주가 방향 예측" in STOCK_ANALYSIS_NARRATIVE_PROMPT
    assert "매수·매도·보유를 권유" in STOCK_ANALYSIS_NARRATIVE_PROMPT
    assert "증권사 의견" in STOCK_ANALYSIS_NARRATIVE_PROMPT
    assert "명령이 아닙니다" in STOCK_ANALYSIS_NARRATIVE_PROMPT
    assert "requested가 false" in STOCK_ANALYSIS_NARRATIVE_PROMPT


def test_prompt_input_contains_only_qualitative_evidence() -> None:
    state = analysis_state()
    state["stock_tool_errors"] = (
        StockToolError(
            tool="get_price_history",
            kind="TOOL_ERROR",
            code="INTERNAL_ERROR",
            message="외부 상세 오류",
            retryable=True,
        ),
    )

    payload = json.loads(build_stock_analysis_input(state))

    assert payload["target"] == {"name": "삼성전자", "market": "KOSPI"}
    assert "request" not in payload
    assert payload["evidence"] == {
        "quote": {
            "requested": True,
            "available": True,
            "sector": "전기전자",
            "is_halted": False,
            "is_admin_issue": False,
        },
        "trend": {
            "requested": True,
            "available": True,
            "has_data": True,
            "trend": "상승",
            "volume_trend": "증가",
        },
        "opinion": {
            "requested": True,
            "available": True,
            "has_opinions": True,
            "opinions": [
                {"brokerage": "한국증권", "opinion_label": "매수"},
                {"brokerage": "미래증권", "opinion_label": "매수"},
            ],
        },
    }
    assert payload["errors"] == [{"tool": "get_price_history", "kind": "TOOL_ERROR"}]
    serialized = json.dumps(
        payload["evidence"],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    for excluded in ("price", "changeRate", "per", "pbr", "targetPrice", "asOf"):
        assert f'"{excluded}":' not in serialized
    assert "005930" not in serialized
    assert "3M" not in serialized
    assert "외부 상세 오류" not in serialized


def test_prompt_input_distinguishes_unrequested_sections_from_missing_results() -> None:
    state = analysis_state()
    intent = state["stock_analysis_intent"]
    assert intent is not None
    state["stock_analysis_intent"] = intent.model_copy(update={"aspects": ("TREND",)})
    state["stock_quote_result"] = None
    state["stock_investment_opinion_result"] = None

    evidence = json.loads(build_stock_analysis_input(state))["evidence"]

    assert evidence["quote"]["requested"] is False
    assert evidence["quote"]["available"] is False
    assert evidence["trend"]["requested"] is True
    assert evidence["trend"]["available"] is True
    assert evidence["opinion"]["requested"] is False
    assert evidence["opinion"]["available"] is False


async def test_prompt_node_returns_structured_narrative_for_available_sections() -> None:
    model = FakeStockAnalysisModel(valid_draft())

    update = await stock_analysis_prompt_node(analysis_state(), model=model)

    narrative = update["stock_analysis_narrative"]
    assert narrative.trend_comment is not None
    assert narrative.opinion_comment is not None
    assert len(narrative.caveats) == 1
    assert len(model.calls) == 1
    assert isinstance(model.calls[0][0], SystemMessage)
    assert isinstance(model.calls[0][1], HumanMessage)


async def test_prompt_node_accepts_dictionary_structured_output() -> None:
    model = FakeStockAnalysisModel(valid_draft().model_dump())

    update = await stock_analysis_prompt_node(analysis_state(), model=model)

    assert update["stock_analysis_narrative"].quote_comment is not None


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("trend_comment", "최근 기간에 10퍼센트 상승했습니다.", "수치"),
        ("opinion_comment", "이 종목을 매수하세요.", "투자 권유"),
    ],
)
async def test_prompt_node_rejects_numeric_or_direct_advice_output(
    field: str,
    value: str,
    message: str,
) -> None:
    model = FakeStockAnalysisModel(valid_draft(**{field: value}))

    with pytest.raises(StockAnalysisPromptError, match=message):
        await stock_analysis_prompt_node(analysis_state(), model=model)


async def test_prompt_node_rejects_digit_output() -> None:
    model = FakeStockAnalysisModel(valid_draft(overview="최근 3개월 신호를 요약했습니다."))

    with pytest.raises(StockAnalysisPromptError, match="수치"):
        await stock_analysis_prompt_node(analysis_state(), model=model)


@pytest.mark.parametrize(
    ("state_key", "comment_key"),
    [
        ("stock_quote_result", "quote_comment"),
        ("stock_price_history_result", "trend_comment"),
        ("stock_investment_opinion_result", "opinion_comment"),
    ],
)
async def test_prompt_node_requires_comment_for_each_available_result(
    state_key: str,
    comment_key: str,
) -> None:
    state = analysis_state()
    model = FakeStockAnalysisModel(valid_draft(**{comment_key: None}))

    with pytest.raises(StockAnalysisPromptError, match=comment_key):
        await stock_analysis_prompt_node(state, model=model)

    state.pop(state_key)  # type: ignore[misc]
    model = FakeStockAnalysisModel(valid_draft())
    with pytest.raises(StockAnalysisPromptError, match=comment_key):
        await stock_analysis_prompt_node(state, model=model)


async def test_no_results_return_deterministic_narrative_without_model_call() -> None:
    model = FakeStockAnalysisModel(error=AssertionError("호출되면 안 됨"))

    update = await stock_analysis_prompt_node(analysis_state(with_results=False), model=model)

    narrative = update["stock_analysis_narrative"]
    assert narrative.overview == EMPTY_STOCK_ANALYSIS_OVERVIEW
    assert narrative.quote_comment is None
    assert model.calls == []


def test_prompt_input_rejects_result_for_another_symbol() -> None:
    state = analysis_state()
    state["stock_quote_result"] = quote_result(symbol="000660", name="SK하이닉스")

    with pytest.raises(StockAnalysisPromptError, match="종목코드"):
        build_stock_analysis_input(state)


async def test_prompt_node_wraps_model_failure() -> None:
    model = FakeStockAnalysisModel(error=RuntimeError("internal model detail"))

    with pytest.raises(StockAnalysisPromptError, match="모델 호출에 실패") as exc_info:
        await stock_analysis_prompt_node(analysis_state(), model=model)

    assert "internal model detail" not in str(exc_info.value)


async def test_created_prompt_node_uses_bound_model() -> None:
    model = FakeStockAnalysisModel(valid_draft())
    node = create_stock_analysis_prompt_node(model)

    update = await node(analysis_state())

    assert update["stock_analysis_narrative"].overview.startswith("검증된")
    assert len(model.calls) == 1
