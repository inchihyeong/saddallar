"""실제 GMS로 종목 시세 질문의 응답 상세도 Intent를 검증한다.

실행할 때마다 토큰을 소모하므로 기본 실행과 CI에서는 건너뛴다.

    RUN_GMS_LIVE=1 uv run pytest tests/integration/test_stock_intent_live.py -v
"""

import os

import pytest
from langchain_core.messages import HumanMessage

from app.config import get_settings
from app.graph.nodes.router import route_node
from app.graph.nodes.stock_identification import stock_analysis_intent_node

pytestmark = pytest.mark.skipif(
    not (os.getenv("RUN_GMS_LIVE") == "1" and get_settings().gms_api_key),
    reason="실제 GMS 호출 검증은 RUN_GMS_LIVE=1과 GMS_API_KEY가 모두 있을 때만 실행합니다.",
)


async def test_buying_context_with_price_question_routes_to_stock_analysis() -> None:
    utterance = "삼성전자 주식을 살까 하는데 지금 가격 얼마야?"

    decision = await route_node({"messages": [HumanMessage(content=utterance)]})

    print(f"\n[라우터] {utterance!r} → {decision['route']}")
    assert decision["route"] == "stock_analysis"


@pytest.mark.parametrize(
    ("utterance", "expected_aspects"),
    [
        (
            "삼성전자 주식을 살까 하는데 지금 가격 얼마야?",
            {"QUOTE_PRICE"},
        ),
        (
            "삼성전자 시가, 고가, 거래량, PER과 PBR을 알려줘",
            {"QUOTE_BASIC"},
        ),
        (
            "삼성전자를 전반적으로 분석해줘",
            {"QUOTE_BASIC", "TREND", "OPINION"},
        ),
    ],
)
async def test_stock_intent_matches_requested_response_depth(
    utterance: str,
    expected_aspects: set[str],
) -> None:
    update = await stock_analysis_intent_node(
        {"messages": [HumanMessage(content=utterance)]}
    )

    intent = update["stock_analysis_intent"]
    assert intent is not None
    print(f"\n[종목 Intent] {utterance!r} → {intent.model_dump()}")
    assert set(intent.aspects) == expected_aspects


@pytest.mark.parametrize(
    "utterance",
    ["삼성전자랑 SK하이닉스 비교해줘", "카카오랑 비슷한 종목 알려줘"],
)
async def test_comparison_requests_route_to_stock_analysis(utterance: str) -> None:
    decision = await route_node({"messages": [HumanMessage(content=utterance)]})

    print(f"\n[라우터] {utterance!r} → {decision['route']}")
    assert decision["route"] == "stock_analysis"


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        (
            "삼성전자랑 SK하이닉스 비교해줘",
            {"mode": "COMPARE", "stock": "삼성전자", "compare_stock": "SK하이닉스"},
        ),
        (
            "삼성전자, SK하이닉스, LG전자 세 종목 비교해줘",
            {"mode": "COMPARE", "too_many_targets": True},
        ),
        ("삼성전자랑 비슷한 종목 알려줘", {"mode": "SIMILAR", "stock": "삼성전자"}),
        ("카카오 경쟁사 어디야?", {"mode": "SIMILAR", "stock": "카카오"}),
    ],
)
async def test_stock_intent_detects_comparison_mode(
    utterance: str,
    expected: dict[str, object],
) -> None:
    update = await stock_analysis_intent_node(
        {"messages": [HumanMessage(content=utterance)]}
    )

    intent = update["stock_analysis_intent"]
    assert intent is not None
    print(f"\n[종목 Intent] {utterance!r} → {intent.model_dump()}")
    for field, value in expected.items():
        assert getattr(intent, field) == value
