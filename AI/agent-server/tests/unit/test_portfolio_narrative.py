"""포트폴리오 정성 설명 생성과 실패 처리 테스트."""

import json

import pytest

from app.graph.nodes.portfolio_error import PORTFOLIO_ERROR_REPLIES, guard_portfolio_narrative
from app.graph.nodes.portfolio_narrative import (
    PortfolioNarrativeError,
    create_portfolio_narrative_node,
    portfolio_narrative_node,
)
from app.graph.state import PortfolioNarrative, PortfolioSignals

SIGNALS = PortfolioSignals(
    position_count_band="LOW",
    top_weight_band="HIGH",
    heavy_position_band="MODERATE",
    cash_band="MODERATE",
    overall_result="PROFIT",
    spread="MIXED",
    top_weight_name="삼성전자",
    top_gainer_name="삼성전자",
    top_loser_name="SK하이닉스",
)

NARRATIVE_PAYLOAD = {
    "overview": "상위 종목 비중이 높은 구성으로 확인됩니다.",
    "concentration_comment": "삼성전자에 쏠림이 두드러집니다.",
    "cash_comment": "현금 보유는 중간 수준입니다.",
    "performance_comment": "종목 간 성과 편차가 있습니다.",
    "caveats": ["업종이나 상관관계는 반영하지 않습니다."],
}


class FakeNarrativeModel:
    def __init__(self, payload):
        self.payload = payload
        self.captured_messages = None

    async def ainvoke(self, messages):
        self.captured_messages = messages
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


async def test_narrative_model_receives_labels_and_no_figures():
    model = FakeNarrativeModel(NARRATIVE_PAYLOAD)

    result = await portfolio_narrative_node({"portfolio_signals": SIGNALS}, model=model)

    assert result["portfolio_narrative"].overview == NARRATIVE_PAYLOAD["overview"]
    payload = json.loads(model.captured_messages[1]["content"])
    assert payload["top_weight_band"] == "HIGH"
    assert payload["top_weight_name"] == "삼성전자"
    # 모델이 수치를 다시 쓰거나 계산할 입력 자체를 주지 않는다.
    assert not any(isinstance(value, (int, float)) for value in payload.values())
    assert "cashRatio" not in payload
    assert "weight" not in payload


async def test_narrative_requires_verified_signals():
    model = FakeNarrativeModel(NARRATIVE_PAYLOAD)

    with pytest.raises(PortfolioNarrativeError):
        await portfolio_narrative_node({"portfolio_signals": None}, model=model)


@pytest.mark.parametrize(
    "payload",
    [
        {**NARRATIVE_PAYLOAD, "caveats": []},
        {**NARRATIVE_PAYLOAD, "overview": ""},
        {**NARRATIVE_PAYLOAD, "sector_comment": "반도체 비중이 높습니다."},
        {"overview": "설명"},
    ],
    ids=["no-caveat", "empty-overview", "extra-field", "missing-caveats"],
)
async def test_contract_violating_narrative_is_rejected(payload):
    model = FakeNarrativeModel(payload)

    with pytest.raises(PortfolioNarrativeError):
        await portfolio_narrative_node({"portfolio_signals": SIGNALS}, model=model)


async def test_created_narrative_node_uses_the_injected_model():
    model = FakeNarrativeModel(NARRATIVE_PAYLOAD)
    node = create_portfolio_narrative_node(model)

    result = await node({"portfolio_signals": SIGNALS})

    assert isinstance(result["portfolio_narrative"], PortfolioNarrative)


async def test_guarded_narrative_failure_preserves_the_verified_figures():
    async def node(state):
        raise PortfolioNarrativeError("정성 설명이 계약을 벗어났습니다.")

    result = await guard_portfolio_narrative(node)({"portfolio_signals": SIGNALS})

    assert result == {"portfolio_error": "NARRATIVE_FAILED", "portfolio_narrative": None}
    assert PORTFOLIO_ERROR_REPLIES["NARRATIVE_FAILED"]


async def test_guarded_narrative_is_skipped_after_an_earlier_failure():
    calls: list[str] = []

    async def node(state):
        calls.append("called")
        return {"portfolio_narrative": None}

    result = await guard_portfolio_narrative(node)({"portfolio_error": "TOOL_REQUIRED"})

    assert result == {}
    assert calls == []


async def test_guarded_narrative_does_not_swallow_unexpected_failures():
    async def node(state):
        raise RuntimeError("GMS 연결 실패")

    with pytest.raises(RuntimeError):
        await guard_portfolio_narrative(node)({"portfolio_signals": SIGNALS})
