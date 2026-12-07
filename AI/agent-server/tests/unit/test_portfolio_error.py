"""포트폴리오 계약 오류가 사용자 응답과 상태로 변환되는지 테스트."""

from typing import get_args

import pytest
from langchain_core.messages import HumanMessage
from pydantic import ValidationError

from app.graph.nodes.portfolio_error import PORTFOLIO_ERROR_REPLIES, guard_portfolio_entry
from app.graph.state import PortfolioErrorCode, PortfolioIntent


def test_every_error_code_has_a_user_facing_reply():
    assert set(PORTFOLIO_ERROR_REPLIES) == set(get_args(PortfolioErrorCode))
    assert all(reply.strip() for reply in PORTFOLIO_ERROR_REPLIES.values())


async def test_guarded_entry_clears_the_previous_turn_error():
    async def node(state):
        return {"portfolio_intent": PortfolioIntent(kind="BALANCE", origin_utterance="잔고")}

    result = await guard_portfolio_entry(node)(
        {"messages": [HumanMessage(content="잔고 알려줘")], "portfolio_error": "TOOL_REQUIRED"}
    )

    assert result["portfolio_error"] is None
    assert result["portfolio_intent"].kind == "BALANCE"


async def test_intent_validation_failure_becomes_an_error_code_without_a_tool_call():
    async def node(state):
        # 구조화 출력이 계약을 벗어나면 pydantic이 검증 단계에서 막는다.
        PortfolioIntent.model_validate({"kind": "PROFIT", "origin_utterance": "음"})

    result = await guard_portfolio_entry(node)(
        {"messages": [HumanMessage(content="내 계좌 어때?")]}
    )

    assert result == {"portfolio_intent": None, "portfolio_error": "INTENT_FAILED"}


async def test_guarded_entry_reraises_validation_error_from_other_sources():
    """Intent 검증 실패만 안내로 바꾸고 불변식 위반은 그대로 드러낸다."""

    async def node(state):
        raise ValueError("포트폴리오 Guardrail에는 사용자 메시지가 필요합니다.")

    with pytest.raises(ValueError):
        await guard_portfolio_entry(node)({"messages": []})


async def test_guarded_entry_does_not_swallow_unexpected_failures():
    async def node(state):
        raise RuntimeError("MCP 연결 실패")

    with pytest.raises(RuntimeError):
        await guard_portfolio_entry(node)({"messages": [HumanMessage(content="잔고")]})


def test_intent_validation_error_is_a_pydantic_validation_error():
    # guard_portfolio_entry가 잡는 예외 종류를 계약으로 고정한다.
    with pytest.raises(ValidationError):
        PortfolioIntent.model_validate({"kind": "PROFIT", "origin_utterance": "음"})
