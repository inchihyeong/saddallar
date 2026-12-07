"""주문 승인 확인 응답 테스트."""

import pytest

from app.graph.nodes.order_confirmation import order_confirmation_node, render_order_confirmation
from app.schemas import OrderApproval


def make_approval(**overrides) -> OrderApproval:
    payload = {
        "approvalId": "approval-1",
        "env": "demo",
        "symbol": "005930",
        "name": "삼성전자",
        "side": "BUY",
        "qty": 1,
        "orderType": "LIMIT",
        "price": 71000,
        "estimatedAmount": 71000,
        "expiresAt": "2026-09-10T12:03:00+09:00",
    }
    payload.update(overrides)
    return OrderApproval.model_validate(payload)


def test_render_limit_buy_confirmation():
    approval = make_approval()

    reply = render_order_confirmation(approval)

    assert reply == (
        "삼성전자 1주를 71,000원 지정가로 매수하는 주문을 준비했습니다. "
        "내용을 확인한 뒤 승인해 주세요."
    )


def test_render_market_full_sell_confirmation_uses_server_qty():
    approval = make_approval(
        side="SELL",
        qty=8,
        orderType="MARKET",
        price=None,
        estimatedAmount=569600,
        isFullSell=True,
    )

    reply = render_order_confirmation(approval)

    assert reply == (
        "보유 중인 삼성전자 8주를 시장가로 전량 매도하는 주문을 준비했습니다. "
        "내용을 확인한 뒤 승인해 주세요."
    )


async def test_confirmation_node_requires_approval():
    with pytest.raises(ValueError, match="approval"):
        await order_confirmation_node({"messages": []})
