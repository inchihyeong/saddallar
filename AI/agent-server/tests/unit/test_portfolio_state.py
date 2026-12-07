"""포트폴리오 Intent와 LangGraph State 계약 테스트."""

import pytest
from pydantic import ValidationError

from app.graph.state import GraphState, PortfolioIntent


@pytest.mark.parametrize("kind", ["BALANCE", "HOLDINGS", "ANALYSIS", "UNKNOWN"])
def test_portfolio_intent_accepts_supported_kinds(kind: str) -> None:
    intent = PortfolioIntent(kind=kind, origin_utterance="내 포트폴리오를 보여줘")

    assert intent.kind == kind


def test_portfolio_intent_allows_optional_stock_identifiers() -> None:
    summary = PortfolioIntent(kind="BALANCE", origin_utterance="내 계좌 총액 알려줘")
    holding = PortfolioIntent(
        kind="HOLDINGS",
        origin_utterance="삼성전자 몇 주 가지고 있어?",
        stock=" 삼성전자 ",
        symbol=" 005930 ",
    )

    assert summary.stock is None
    assert summary.symbol is None
    assert holding.stock == "삼성전자"
    assert holding.symbol == "005930"


def test_graph_state_accepts_portfolio_intent() -> None:
    intent = PortfolioIntent(kind="ANALYSIS", origin_utterance="포트폴리오 비중 분석해줘")
    state: GraphState = {"portfolio_intent": intent}

    assert state["portfolio_intent"] is intent


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "BALANCE", "origin_utterance": ""},
        {"kind": "PERFORMANCE", "origin_utterance": "수익률 알려줘"},
        {"kind": "HOLDINGS", "origin_utterance": "보유 종목", "stock": ""},
        {"kind": "HOLDINGS", "origin_utterance": "보유 종목", "symbol": "   "},
        {"kind": "ANALYSIS", "origin_utterance": "포트폴리오 분석", "unexpected": True},
    ],
)
def test_portfolio_intent_rejects_invalid_contract_values(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        PortfolioIntent.model_validate(payload)
