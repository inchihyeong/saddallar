"""종목 분석 Intent와 LangGraph State 계약 테스트."""

import pytest
from pydantic import ValidationError

from app.graph.state import GraphState, StockAnalysisAspect, StockAnalysisIntent


@pytest.mark.parametrize(
    "aspect", ["QUOTE_PRICE", "QUOTE_BASIC", "TREND", "OPINION"]
)
def test_stock_analysis_intent_accepts_supported_aspects(
    aspect: StockAnalysisAspect,
) -> None:
    intent = StockAnalysisIntent(
        origin_utterance="삼성전자 분석해줘",
        stock="삼성전자",
        aspects=(aspect,),
    )

    assert intent.aspects == (aspect,)


def test_stock_analysis_intent_preserves_composite_request() -> None:
    intent = StockAnalysisIntent(
        origin_utterance="삼성전자 최근 3개월 추세와 목표주가 알려줘",
        stock=" 삼성전자 ",
        symbol="005930",
        aspects=("TREND", "OPINION"),
        period="3M",
    )

    assert intent.stock == "삼성전자"
    assert intent.symbol == "005930"
    assert intent.aspects == ("TREND", "OPINION")
    assert intent.period == "3M"


def test_stock_analysis_intent_allows_partial_slots_for_follow_up() -> None:
    intent = StockAnalysisIntent(origin_utterance="그 종목도 분석해줘")

    assert intent.stock is None
    assert intent.symbol is None
    assert intent.aspects == ()
    assert intent.period is None


def test_graph_state_accepts_stock_analysis_intent_and_missing_slots() -> None:
    intent = StockAnalysisIntent(
        origin_utterance="삼성전자 추세 알려줘",
        stock="삼성전자",
        aspects=("TREND",),
    )
    state: GraphState = {
        "stock_analysis_intent": intent,
        "stock_analysis_missing_slots": ("target",),
    }

    assert state["stock_analysis_intent"] is intent
    assert state["stock_analysis_missing_slots"] == ("target",)


@pytest.mark.parametrize(
    "payload",
    [
        {"origin_utterance": ""},
        {"origin_utterance": "삼성전자", "stock": ""},
        {"origin_utterance": "삼성전자", "symbol": "5930"},
        {"origin_utterance": "삼성전자", "symbol": "abcdef"},  # 소문자. 대문자 영숫자는 실제 코드
        {"origin_utterance": "삼성전자", "aspects": ("FINANCIALS",)},
        {"origin_utterance": "삼성전자", "aspects": ("TREND", "TREND")},
        {"origin_utterance": "삼성전자", "period": "6M"},
        {"origin_utterance": "삼성전자", "unexpected": True},
    ],
)
def test_stock_analysis_intent_rejects_invalid_contract_values(
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        StockAnalysisIntent.model_validate(payload)


@pytest.mark.parametrize("symbol", ["005930", "0194M0", "00088K", "Q500001", "J0036221D"])
def test_실제_종목마스터의_코드_형식을_전부_받는다(symbol: str) -> None:
    """2026-09-21 KIS 마스터 기준 — 6자(영문 섞임·우선주 K), 7자(ETN), 9자(신주인수권).
    하나라도 거절하면 검색 결과에 그 종목이 섞일 때 후보 전체가 무효가 된다."""
    from app.graph.state import StockSearchCandidate

    StockSearchCandidate.model_validate({"symbol": symbol, "name": "x", "market": "KOSPI"})
