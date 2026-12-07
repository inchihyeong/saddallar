"""주문 의도를 구조화하고 위험하거나 불완전한 Tool 호출을 사전에 막는다."""

from langchain_core.messages import AIMessage, HumanMessage

from app.clients.llm import get_llm
from app.config import get_settings
from app.graph.nodes.reply_source import fixed_reply
from app.graph.state import GraphState, OrderIntent, OrderSlot

ORDER_INTENT_PROMPT = """사용자의 최신 주문 관련 요청을 구조화하세요.
- CREATE: 매수·매도 승인안 생성
- HISTORY: 주문·체결·미체결 내역 조회
- ORDERABLE: 매수·매도 가능 수량 조회
- CANCEL: 주문 취소 요청
- MODIFY: 주문 정정 요청
- UNKNOWN: 위 분류를 확정할 수 없는 주문 관련 요청
이전 대화가 있어야 이해되는 후속 발화는 대화 맥락을 반영하세요.
ORDERABLE로 시작한 대화라도 사용자가 이어서 주문을 진행하겠다고 밝히면 CREATE로 분류하세요.
"응", "사줘", "그걸로 진행해줘", "시장가로 해줘" 같은 동의·진행 표현이 여기에 해당합니다.
앞선 대화에서 이미 말한 종목, 방향, 수량은 후속 발화에서도 그대로 유지하세요.
사용자가 직접 말하지 않은 종목, 방향, 수량, 주문유형, 가격은 추측하지 말고 null로 두세요.
symbol에는 6자리 숫자 종목코드만 넣으세요. 종목명은 stock에 넣고, 종목코드를 모르면
symbol은 null로 두세요.
전량·모두·다·보유분 전체·ALL은 quantity="ALL"로 보존하세요.
지정가는 LIMIT, 시장가는 MARKET으로 표기하세요."""

_SLOT_LABELS: dict[OrderSlot, str] = {
    "stock": "종목",
    "side": "매수·매도 방향",
    "quantity": "수량",
    "order_type": "주문 유형(지정가·시장가)",
    "price": "지정가 가격",
}

# 주문 유형은 사용자가 용어를 모를 수 있어 선택지의 뜻을 함께 알려준다. 지정가를 고르면
# 가격이 곧바로 필요하므로 한 번에 물어 왕복을 줄인다.
ORDER_TYPE_QUESTION = (
    "지금 가격으로 바로 체결되는 시장가와, 원하는 가격을 직접 정하는 지정가 중 "
    "어느 쪽으로 할까요? 지정가라면 가격도 함께 말씀해 주세요."
)
ORDER_TYPE_HINT = (
    "시장가는 지금 가격으로 바로 체결되고, 지정가는 원하는 가격을 직접 정합니다."
)
LIMIT_PRICE_QUESTION = "지정가로 주문할 가격을 원 단위로 말씀해 주세요."
ORDER_INTENT_REQUIRED_REPLY = "주문 요청을 확인하지 못했습니다. 주문 내용을 다시 말씀해 주세요."

UNSUPPORTED_FULL_BUY_REPLY = (
    "전량 매수는 지원하지 않습니다. 매수할 수량을 주 단위로 지정해 주세요."
)
UNSUPPORTED_CANCEL_REPLY = (
    "주문 취소는 지원하지 않습니다. 미체결 상태는 확인할 수 있으며, "
    "취소는 증권사 앱(HTS/MTS)에서 직접 해 주세요."
)
UNSUPPORTED_MODIFY_REPLY = (
    "주문 정정은 지원하지 않습니다. 현재 주문 상태를 확인한 뒤, "
    "정정은 증권사 앱(HTS/MTS)에서 직접 해 주세요."
)


def missing_order_slots(intent: OrderIntent) -> tuple[OrderSlot, ...]:
    """주문 승인안을 만들기 전에 사용자에게 확인할 필드를 반환한다."""
    if intent.kind != "CREATE":
        return ()

    missing: list[OrderSlot] = []
    if intent.stock is None and intent.symbol is None:
        missing.append("stock")
    if intent.side is None:
        missing.append("side")
    if intent.quantity is None:
        missing.append("quantity")
    if intent.order_type is None:
        missing.append("order_type")
    elif intent.order_type == "LIMIT" and intent.price is None:
        missing.append("price")
    return tuple(missing)


def should_block_order(state: GraphState) -> bool:
    """Tool 호출 전에 사용자 응답으로 돌려보내야 하는 상태인지 판정한다."""
    intent = state.get("order_intent")
    if intent is None:
        return True
    if intent.kind in ("CANCEL", "MODIFY"):
        return True
    if intent.kind != "CREATE":
        return False
    if state.get("order_missing_slots"):
        return True
    return intent.quantity == "ALL" and intent.side == "BUY"


def render_order_guardrail_reply(state: GraphState) -> str:
    """차단 이유를 사용자가 다음 행동을 알 수 있는 문구로 바꾼다."""
    intent = state.get("order_intent")
    if intent is None:
        return ORDER_INTENT_REQUIRED_REPLY
    if intent.kind == "CANCEL":
        return UNSUPPORTED_CANCEL_REPLY
    if intent.kind == "MODIFY":
        return UNSUPPORTED_MODIFY_REPLY
    if intent.kind == "CREATE" and intent.quantity == "ALL" and intent.side == "BUY":
        return UNSUPPORTED_FULL_BUY_REPLY

    missing = state.get("order_missing_slots", ())
    if not missing:
        return ORDER_INTENT_REQUIRED_REPLY
    # 남은 값이 주문 유형뿐이면 용어를 설명하며 묻고, 가격뿐이면 가격만 묻는다.
    if missing == ("order_type",):
        return ORDER_TYPE_QUESTION
    if missing == ("price",):
        return LIMIT_PRICE_QUESTION
    labels = ", ".join(_SLOT_LABELS[slot] for slot in missing)
    reply = f"주문을 준비하려면 다음 정보를 말씀해 주세요: {labels}."
    return f"{reply} {ORDER_TYPE_HINT}" if "order_type" in missing else reply


def _conversation_messages(state: GraphState) -> list[HumanMessage | AIMessage]:
    return [
        message
        for message in state["messages"]
        if isinstance(message, HumanMessage)
        or (isinstance(message, AIMessage) and not message.tool_calls and bool(message.text))
    ][-8:]


async def order_guardrail_node(state: GraphState) -> dict:
    """대화에서 주문 Intent를 추출하고 필수 슬롯을 검증한다."""
    messages = _conversation_messages(state)
    latest_user = next(
        (message.text for message in reversed(messages) if isinstance(message, HumanMessage)),
        None,
    )
    if not latest_user:
        raise ValueError("주문 Guardrail에는 사용자 메시지가 필요합니다.")

    settings = get_settings()
    model = get_llm(settings.llm_model_utility).with_structured_output(OrderIntent)
    intent = await model.ainvoke(
        [{"role": "system", "content": ORDER_INTENT_PROMPT}, *messages]
    )
    if isinstance(intent, dict):
        intent = OrderIntent.model_validate(intent)
    # 출처 필드는 모델이 요약하거나 바꾸지 못하도록 최신 사용자 원문으로 고정한다.
    intent = intent.model_copy(update={"origin_utterance": latest_user})

    return {
        "order_intent": intent,
        "order_missing_slots": missing_order_slots(intent),
    }


async def order_guardrail_reply_node(state: GraphState) -> dict[str, list[AIMessage]]:
    """차단된 주문 요청에 Tool을 호출하지 않고 안내한다."""
    return {"messages": [fixed_reply(render_order_guardrail_reply(state))]}
