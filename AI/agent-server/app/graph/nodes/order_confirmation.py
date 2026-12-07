"""구조화된 주문 승인안으로 사용자 확인 응답을 만든다."""

from langchain_core.messages import AIMessage

from app.graph.nodes.reply_source import fixed_reply
from app.graph.state import GraphState
from app.schemas import OrderApproval


def render_order_confirmation(approval: OrderApproval) -> str:
    """MCP가 확정한 주문 값만 사용해 승인 요청 문구를 만든다."""
    side = "매수" if approval.side == "BUY" else "매도"
    order_method = (
        f"{approval.price:,}원 지정가"
        if approval.order_type == "LIMIT"
        else "시장가"
    )
    holding = "보유 중인 " if approval.is_full_sell else ""
    full_sell = "전량 " if approval.is_full_sell else ""

    return (
        f"{holding}{approval.name} {approval.qty:,}주를 {order_method}로 "
        f"{full_sell}{side}하는 주문을 준비했습니다. "
        "내용을 확인한 뒤 승인해 주세요."
    )


async def order_confirmation_node(state: GraphState) -> dict[str, list[AIMessage]]:
    """승인안이 만들어진 주문을 LLM 재호출 없이 사용자에게 확인시킨다."""
    approval = state.get("approval")
    if approval is None:
        raise ValueError("주문 확인 응답에는 approval이 필요합니다.")
    return {"messages": [fixed_reply(render_order_confirmation(approval))]}
