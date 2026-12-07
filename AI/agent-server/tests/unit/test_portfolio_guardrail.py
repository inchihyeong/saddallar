"""포트폴리오 Intent 추출과 계좌 Tool 호출 전 차단 판정 테스트."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.graph.nodes.portfolio_error import PORTFOLIO_ERROR_REPLIES
from app.graph.nodes.portfolio_guardrail import (
    UNKNOWN_PORTFOLIO_REPLY,
    create_portfolio_guardrail_node,
    portfolio_guardrail_node,
    portfolio_guardrail_reply_node,
    render_portfolio_guardrail_reply,
    should_block_portfolio,
)
from app.graph.state import PortfolioIntent


class FakeIntentModel:
    """구조화 출력 모델을 대신해 고정된 Intent를 돌려준다."""

    def __init__(self, payload: dict):
        self.payload = payload
        self.captured_messages = None

    async def ainvoke(self, messages):
        self.captured_messages = messages
        return self.payload


async def test_guardrail_extracts_intent_and_preserves_latest_user_utterance():
    model = FakeIntentModel(
        {
            "kind": "HOLDINGS",
            "origin_utterance": "모델이 바꾼 문장",
            "stock": "삼성전자",
        }
    )
    latest = "그럼 삼성전자는 몇 주 있어?"
    state = {
        "messages": [
            HumanMessage(content="내 보유 종목 알려줘"),
            AIMessage(content="보유 종목을 확인해 드릴게요."),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_holdings",
                        "args": {},
                        "id": "old-call",
                        "type": "tool_call",
                    }
                ],
            ),
            ToolMessage(content="이전 결과", tool_call_id="old-call"),
            HumanMessage(content=latest),
        ]
    }

    result = await portfolio_guardrail_node(state, model=model)

    assert result["portfolio_intent"].kind == "HOLDINGS"
    assert result["portfolio_intent"].origin_utterance == latest
    assert result["portfolio_intent"].stock == "삼성전자"
    # ToolMessage와 tool_calls를 다시 보내면 OpenAI 메시지 순서 제약을 깨뜨린다.
    assert [message.type for message in model.captured_messages[1:]] == [
        "human",
        "ai",
        "human",
    ]


async def test_guardrail_requires_a_user_message():
    model = FakeIntentModel({"kind": "BALANCE", "origin_utterance": "잔고"})

    with pytest.raises(ValueError):
        await portfolio_guardrail_node(
            {"messages": [AIMessage(content="안내드립니다.")]}, model=model
        )


async def test_created_guardrail_node_uses_the_injected_model():
    model = FakeIntentModel({"kind": "ANALYSIS", "origin_utterance": "분석"})
    node = create_portfolio_guardrail_node(model)

    result = await node({"messages": [HumanMessage(content="포트폴리오 분석해줘")]})

    assert result["portfolio_intent"].kind == "ANALYSIS"
    assert result["portfolio_intent"].origin_utterance == "포트폴리오 분석해줘"


@pytest.mark.parametrize(
    ("state", "blocked"),
    [
        ({"messages": []}, True),
        ({"portfolio_intent": None}, True),
        (
            {"portfolio_intent": PortfolioIntent(kind="UNKNOWN", origin_utterance="음")},
            True,
        ),
        (
            {
                "portfolio_intent": PortfolioIntent(kind="BALANCE", origin_utterance="잔고"),
                "portfolio_error": "INTENT_FAILED",
            },
            True,
        ),
        (
            {"portfolio_intent": PortfolioIntent(kind="BALANCE", origin_utterance="잔고")},
            False,
        ),
        (
            {"portfolio_intent": PortfolioIntent(kind="ANALYSIS", origin_utterance="분석")},
            False,
        ),
    ],
    ids=["no-intent", "null-intent", "unknown", "intent-error", "balance", "analysis"],
)
def test_only_resolved_intents_reach_the_account_tool(state, blocked):
    assert should_block_portfolio(state) is blocked


def test_guardrail_reply_distinguishes_unclear_request_from_intent_failure():
    unclear = {"portfolio_intent": PortfolioIntent(kind="UNKNOWN", origin_utterance="음")}
    failed = {"portfolio_intent": None, "portfolio_error": "INTENT_FAILED"}

    assert render_portfolio_guardrail_reply(unclear) == UNKNOWN_PORTFOLIO_REPLY
    assert render_portfolio_guardrail_reply(failed) == PORTFOLIO_ERROR_REPLIES["INTENT_FAILED"]


async def test_guardrail_reply_node_ends_without_calling_an_account_tool():
    state = {"portfolio_intent": PortfolioIntent(kind="UNKNOWN", origin_utterance="음")}

    result = await portfolio_guardrail_reply_node(state)

    [message] = result["messages"]
    assert message.text == UNKNOWN_PORTFOLIO_REPLY
    assert not message.tool_calls
