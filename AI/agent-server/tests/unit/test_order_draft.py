"""승인안 Tool 호출을 코드가 만드는지, 실패를 그대로 전달하는지 테스트."""

import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.graph.nodes.order_draft import (
    ORDER_DRAFT_FAILED_REPLY,
    build_order_draft_args,
    order_draft_tool_call_node,
    render_order_draft_error,
)
from app.graph.state import OrderIntent, ResolvedStock

RESOLVED = ResolvedStock(symbol="005930", name="삼성전자", source="SEARCH_RESULT")


def intent(**overrides) -> OrderIntent:
    payload = {
        "kind": "CREATE",
        "origin_utterance": "삼성전자 1주 시장가로 사줘",
        "stock": "삼성전자",
        "side": "BUY",
        "quantity": 1,
        "order_type": "MARKET",
    }
    payload.update(overrides)
    return OrderIntent.model_validate(payload)


def state(**overrides) -> dict:
    base = {"order_intent": intent(), "order_resolved_stock": RESOLVED}
    base.update(overrides)
    return base


def test_market_order_args_come_from_the_intent_and_resolved_stock():
    args = build_order_draft_args(state())

    assert args == {
        "symbol": "005930",
        "side": "BUY",
        "order_type": "MARKET",
        "origin_utterance": "삼성전자 1주 시장가로 사줘",
        "qty": 1,
    }
    # 시장가에는 가격을 보내지 않는다.
    assert "price" not in args


def test_limit_order_carries_the_user_supplied_price():
    args = build_order_draft_args(
        state(order_intent=intent(order_type="LIMIT", price=70_000))
    )

    assert args["order_type"] == "LIMIT"
    assert args["price"] == 70_000


def test_full_sell_sends_the_flag_instead_of_a_quantity():
    args = build_order_draft_args(
        state(order_intent=intent(side="SELL", quantity="ALL"))
    )

    # 매도 수량은 Tool이 sellableQty로 확정한다. 직접 계산하지 않는다.
    assert args["full_sell"] is True
    assert "qty" not in args


def test_full_buy_is_rejected_before_the_tool_call():
    with pytest.raises(ValueError):
        build_order_draft_args(state(order_intent=intent(side="BUY", quantity="ALL")))


@pytest.mark.parametrize(
    "overrides",
    [
        {"order_resolved_stock": None},
        {"order_intent": intent(kind="HISTORY")},
        {"order_intent": intent(order_type="LIMIT", price=None)},
        {"order_intent": intent(quantity=None)},
    ],
    ids=["no-stock", "not-create", "limit-without-price", "no-quantity"],
)
def test_incomplete_state_never_produces_a_tool_call(overrides):
    with pytest.raises(ValueError):
        build_order_draft_args(state(**overrides))


async def test_tool_call_node_emits_one_create_order_draft_call():
    first = await order_draft_tool_call_node(state())
    second = await order_draft_tool_call_node(state())

    [message] = first["messages"]
    assert isinstance(message, AIMessage)
    assert message.text == ""
    [call] = message.tool_calls
    assert call["name"] == "create_order_draft"
    assert call["args"]["symbol"] == "005930"
    # 체크포인트에 여러 턴이 쌓여도 ToolMessage와의 짝이 섞이지 않아야 한다.
    assert call["id"] != second["messages"][0].tool_calls[0]["id"]


def test_tool_error_message_is_passed_through_unchanged():
    message = ToolMessage(
        content=json.dumps(
            {"ok": False, "error": {"code": "INSUFFICIENT_FUNDS", "message": "잔고가 부족합니다."}},
            ensure_ascii=False,
        ),
        tool_call_id="call-1",
        name="create_order_draft",
    )

    assert render_order_draft_error({"messages": [message]}) == "잔고가 부족합니다."


@pytest.mark.parametrize(
    "message",
    [
        ToolMessage(content="not-json", tool_call_id="c", name="create_order_draft"),
        ToolMessage(
            content=json.dumps({"ok": False, "error": {"code": "INTERNAL"}}),
            tool_call_id="c",
            name="create_order_draft",
        ),
        ToolMessage(content="{}", tool_call_id="c", name="search_stock"),
        AIMessage(content="주문을 넣었습니다."),
    ],
    ids=["malformed", "no-message", "other-tool", "not-a-tool-result"],
)
def test_unreadable_failures_fall_back_to_a_safe_reply(message):
    assert render_order_draft_error({"messages": [message]}) == ORDER_DRAFT_FAILED_REPLY
