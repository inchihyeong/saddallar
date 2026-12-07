"""Intent에 대응하는 계좌 Tool 호출을 LLM 없이 만드는지 테스트."""

import pytest

from app.graph.nodes.portfolio_tools import portfolio_tool_call_node
from app.graph.state import PortfolioIntent


@pytest.mark.parametrize(
    ("kind", "tool_name"),
    [
        ("BALANCE", "get_account_balance"),
        ("HOLDINGS", "get_holdings"),
        ("ANALYSIS", "analyze_portfolio"),
    ],
)
async def test_tool_call_node_creates_one_argument_free_call_for_intent(kind, tool_name):
    state = {"portfolio_intent": PortfolioIntent(kind=kind, origin_utterance="계좌 알려줘")}

    first = await portfolio_tool_call_node(state)
    second = await portfolio_tool_call_node(state)

    [message] = first["messages"]
    assert message.text == ""
    assert [(call["name"], call["args"]) for call in message.tool_calls] == [(tool_name, {})]
    # 체크포인트에 여러 턴이 쌓여도 ToolMessage와의 짝이 섞이지 않아야 한다.
    assert message.tool_calls[0]["id"] != second["messages"][0].tool_calls[0]["id"]


@pytest.mark.parametrize(
    "intent",
    [None, PortfolioIntent(kind="UNKNOWN", origin_utterance="내 계좌 괜찮아?")],
    ids=["missing", "unknown"],
)
async def test_tool_call_node_rejects_unresolved_intent(intent):
    with pytest.raises(ValueError):
        await portfolio_tool_call_node({"portfolio_intent": intent})
