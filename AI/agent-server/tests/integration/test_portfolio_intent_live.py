"""실제 GMS를 호출해 포트폴리오 Intent 분류가 UNKNOWN으로 새지 않는지 검증한다.

실행할 때마다 토큰을 소모하므로 기본 실행에서는 건너뛴다. CI(`uv run pytest`)도
tests 전체를 돌리므로 RUN_GMS_LIVE와 GMS_API_KEY가 모두 있을 때만 실행되게 이중으로 막는다.

    RUN_GMS_LIVE=1 uv run pytest tests/integration/test_portfolio_intent_live.py -v

"포트폴리오 분석해줘"처럼 확인할 항목을 좁히지 않은 요청이 UNKNOWN으로 분류되어
계좌 Tool을 한 번도 호출하지 못하고 안내 문구만 나가던 회귀를 막는다. Prompt 문구는
모델이 해석하는 값이므로 문자열 단언이 아니라 실제 분류 결과로만 확인할 수 있다.
"""

import os

import pytest
from langchain_core.messages import HumanMessage

from app.clients.llm import get_llm
from app.config import get_settings
from app.graph.nodes.portfolio_guardrail import should_block_portfolio
from app.graph.state import PortfolioIntent
from app.prompts.portfolio import PORTFOLIO_INTENT_PROMPT

# GMS_API_KEY는 .env로 들어오므로 os.environ이 아니라 Settings에서 확인한다.
pytestmark = pytest.mark.skipif(
    not (os.getenv("RUN_GMS_LIVE") == "1" and get_settings().gms_api_key),
    reason="실제 GMS 호출 검증은 RUN_GMS_LIVE=1과 GMS_API_KEY가 모두 있을 때만 실행합니다.",
)

# Intent 분류는 운영과 동일한 보조 모델을 써야 검증 대상이 유지된다.
INTENT_CASES = [
    # 확인할 항목을 좁히지 않은 포괄적 분석 요청.
    ("포트폴리오 분석해줘", "ANALYSIS"),
    ("내 포트폴리오 분석", "ANALYSIS"),
    ("내 포트폴리오 어때?", "ANALYSIS"),
    # 개별 분석 항목을 지목한 요청.
    ("종목별 비중 알려줘", "ANALYSIS"),
    ("내 수익률 어때?", "ANALYSIS"),
    ("내 계좌 잔고 알려줘", "BALANCE"),
    ("예수금 얼마야?", "BALANCE"),
    ("순자산 알려줘", "BALANCE"),
    ("보유 종목 알려줘", "HOLDINGS"),
    ("삼성전자 몇 주 있어?", "HOLDINGS"),
    # 포트폴리오와 무관한 요청은 계속 UNKNOWN이어야 한다.
    ("오늘 날씨 어때?", "UNKNOWN"),
    ("안녕하세요", "UNKNOWN"),
]


async def classify(utterance: str) -> PortfolioIntent:
    settings = get_settings()
    model = get_llm(settings.llm_model_utility).with_structured_output(PortfolioIntent)
    intent = await model.ainvoke(
        [
            {"role": "system", "content": PORTFOLIO_INTENT_PROMPT},
            HumanMessage(content=utterance),
        ]
    )
    if isinstance(intent, dict):
        intent = PortfolioIntent.model_validate(intent)
    return intent


@pytest.mark.parametrize(("utterance", "expected_kind"), INTENT_CASES)
async def test_portfolio_intent_is_classified_for_real_utterances(utterance, expected_kind):
    intent = await classify(utterance)

    assert intent.kind == expected_kind


@pytest.mark.parametrize(
    "utterance",
    ["포트폴리오 분석해줘", "내 포트폴리오 분석", "내 포트폴리오 어때?"],
)
async def test_broad_analysis_request_reaches_the_account_tool(utterance):
    """포괄적 분석 요청이 Tool 호출 전에 차단되지 않는지 그래프 분기로 확인한다."""
    intent = await classify(utterance)

    assert should_block_portfolio({"portfolio_intent": intent}) is False


async def test_unrelated_request_is_still_blocked_before_the_account_tool():
    intent = await classify("오늘 날씨 어때?")

    assert should_block_portfolio({"portfolio_intent": intent}) is True
