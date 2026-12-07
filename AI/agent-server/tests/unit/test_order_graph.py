"""주문 그래프의 조건부 라우팅 단위 테스트."""

import pytest
from langchain_core.messages import AIMessage
from langgraph.graph import END

from app.graph.builder import _after_agent, _after_order_approval, _route_to_agent
from app.graph.nodes.agent import ITERATION_LIMIT_REPLY, iteration_limit_node
from app.schemas import OrderApproval


def tool_call_message() -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": "get_order_history",
                "args": {},
                "id": "call-1",
                "type": "tool_call",
            }
        ],
    )


def make_approval() -> OrderApproval:
    return OrderApproval.model_validate(
        {
            "approvalId": "approval-1",
            "env": "demo",
            "symbol": "005930",
            "name": "삼성전자",
            "side": "BUY",
            "qty": 1,
            "orderType": "MARKET",
            "price": None,
            "estimatedAmount": 71000,
            "expiresAt": "2026-09-10T12:03:00+09:00",
        }
    )


@pytest.mark.parametrize(
    ("route", "expected"),
    [
        ("order", "order_guardrail"),
        ("general", "general_reply"),
        ("finance_education", "finance_education_agent"),
        ("unsupported", "unsupported_reply"),
        ("portfolio", "portfolio_guardrail"),
        ("stock_analysis", "stock_analysis_intent"),
    ],
)
def test_feature_route_selects_expected_entry_node(route, expected):
    assert _route_to_agent({"route": route}) == expected


def test_order_agent_without_tool_call_ends_graph():
    state = {"messages": [AIMessage(content="답변")], "iteration": 1}

    assert _after_agent("order", 3, state) == END


def test_order_agent_with_tool_call_routes_to_order_tools():
    state = {"messages": [tool_call_message()], "iteration": 1}

    assert _after_agent("order", 3, state) == "order_tools"


def test_order_agent_at_iteration_limit_does_not_execute_next_tool_call():
    state = {"messages": [tool_call_message()], "iteration": 3}

    assert _after_agent("order", 3, state) == "iteration_limit"


@pytest.mark.parametrize(
    ("approval", "expected"),
    [(None, "order_agent"), (make_approval(), "order_confirmation")],
)
def test_order_approval_selects_confirmation_only_on_success(approval, expected):
    assert _after_order_approval({"approval": approval}) == expected


async def test_iteration_limit_returns_safe_retry_message():
    result = await iteration_limit_node({"messages": []})

    assert result["messages"][0].text == ITERATION_LIMIT_REPLY
