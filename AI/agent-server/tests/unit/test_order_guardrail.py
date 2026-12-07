"""주문 Guardrail 테스트."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import ValidationError

from app.graph.nodes.order_guardrail import (
    LIMIT_PRICE_QUESTION,
    ORDER_INTENT_REQUIRED_REPLY,
    ORDER_TYPE_HINT,
    ORDER_TYPE_QUESTION,
    UNSUPPORTED_CANCEL_REPLY,
    UNSUPPORTED_FULL_BUY_REPLY,
    UNSUPPORTED_MODIFY_REPLY,
    missing_order_slots,
    order_guardrail_node,
    render_order_guardrail_reply,
    should_block_order,
)
from app.graph.state import OrderIntent


def create_intent(**overrides) -> OrderIntent:
    payload = {
        "kind": "CREATE",
        "origin_utterance": "삼성전자 1주 시장가로 매수해줘",
        "stock": "삼성전자",
        "side": "BUY",
        "quantity": 1,
        "order_type": "MARKET",
    }
    payload.update(overrides)
    return OrderIntent.model_validate(payload)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"stock": None}, ("stock",)),
        ({"side": None}, ("side",)),
        ({"quantity": None}, ("quantity",)),
        ({"order_type": None}, ("order_type",)),
        ({"order_type": "LIMIT", "price": None}, ("price",)),
        ({"order_type": "MARKET", "price": None}, ()),
    ],
)
def test_missing_order_slots(overrides, expected):
    assert missing_order_slots(create_intent(**overrides)) == expected


@pytest.mark.parametrize("kind", ["HISTORY", "ORDERABLE", "UNKNOWN"])
def test_non_mutating_order_intents_are_not_blocked(kind):
    intent = OrderIntent(kind=kind, origin_utterance="주문 조회")
    state = {"order_intent": intent, "order_missing_slots": ()}

    assert should_block_order(state) is False


def test_incomplete_create_is_blocked_with_missing_slot_reply():
    intent = create_intent(quantity=None, order_type=None)
    state = {
        "order_intent": intent,
        "order_missing_slots": missing_order_slots(intent),
    }

    assert should_block_order(state) is True
    assert render_order_guardrail_reply(state) == (
        "주문을 준비하려면 다음 정보를 말씀해 주세요: 수량, 주문 유형(지정가·시장가). "
        "시장가는 지금 가격으로 바로 체결되고, 지정가는 원하는 가격을 직접 정합니다."
    )


def test_full_buy_is_blocked_before_tool_call():
    intent = create_intent(quantity="ALL")
    state = {"order_intent": intent, "order_missing_slots": ()}

    assert should_block_order(state) is True
    assert render_order_guardrail_reply(state) == UNSUPPORTED_FULL_BUY_REPLY


def test_full_sell_with_complete_slots_is_allowed():
    intent = create_intent(side="SELL", quantity="ALL")
    state = {"order_intent": intent, "order_missing_slots": ()}

    assert should_block_order(state) is False


def test_symbol_satisfies_stock_slot():
    intent = create_intent(stock=None, symbol="005930")

    assert missing_order_slots(intent) == ()


@pytest.mark.parametrize(
    ("kind", "reply"),
    [("CANCEL", UNSUPPORTED_CANCEL_REPLY), ("MODIFY", UNSUPPORTED_MODIFY_REPLY)],
)
def test_unsupported_order_mutation_is_blocked(kind, reply):
    intent = OrderIntent(kind=kind, origin_utterance="주문 변경해줘")
    state = {"order_intent": intent, "order_missing_slots": ()}

    assert should_block_order(state) is True
    assert render_order_guardrail_reply(state) == reply


async def test_guardrail_extracts_intent_and_preserves_latest_user_utterance(monkeypatch):
    captured_messages = None

    class FakeStructuredLLM:
        def with_structured_output(self, schema):
            assert schema is OrderIntent
            return self

        async def ainvoke(self, messages):
            nonlocal captured_messages
            captured_messages = messages
            return {
                "kind": "CREATE",
                "origin_utterance": "모델이 바꾼 문장",
                "stock": "삼성전자",
                "side": "SELL",
                "quantity": "ALL",
                "order_type": None,
            }

    monkeypatch.setattr(
        "app.graph.nodes.order_guardrail.get_llm", lambda *a, **kw: FakeStructuredLLM()
    )
    latest = "그럼 삼성전자 보유분은 다 팔아줘"
    state = {
        "messages": [
            HumanMessage(content="삼성전자 주문할래"),
            AIMessage(content="주문 내용을 말씀해 주세요."),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_stock_quote",
                        "args": {"symbol": "005930"},
                        "id": "call-1",
                        "type": "tool_call",
                    }
                ],
            ),
            ToolMessage(content="도구 결과", tool_call_id="call-1"),
            HumanMessage(content=latest),
        ]
    }

    result = await order_guardrail_node(state)

    assert result["order_intent"].quantity == "ALL"
    assert result["order_intent"].origin_utterance == latest
    assert result["order_missing_slots"] == ("order_type",)
    assert [message.type for message in captured_messages[1:]] == ["human", "ai", "human"]


def test_order_type_question_explains_both_choices_and_asks_for_price():
    intent = create_intent(order_type=None)
    state = {"order_intent": intent, "order_missing_slots": missing_order_slots(intent)}

    reply = render_order_guardrail_reply(state)

    assert reply == ORDER_TYPE_QUESTION
    # 용어를 모르는 사용자가 고를 수 있도록 두 선택지의 뜻을 함께 알려준다.
    assert "시장가" in reply and "지정가" in reply
    assert "바로 체결" in reply
    # 지정가를 고르면 가격이 곧바로 필요하므로 한 번에 물어 왕복을 줄인다.
    assert "가격도 함께" in reply
    assert "주문 유형" not in reply


def test_limit_price_question_is_asked_on_its_own():
    intent = create_intent(order_type="LIMIT", price=None)
    state = {"order_intent": intent, "order_missing_slots": missing_order_slots(intent)}

    assert render_order_guardrail_reply(state) == LIMIT_PRICE_QUESTION


def test_multi_slot_reply_still_explains_the_order_type_choice():
    intent = create_intent(quantity=None, order_type=None)
    state = {"order_intent": intent, "order_missing_slots": missing_order_slots(intent)}

    reply = render_order_guardrail_reply(state)

    assert reply.startswith("주문을 준비하려면 다음 정보를 말씀해 주세요:")
    assert reply.endswith(ORDER_TYPE_HINT)


def test_multi_slot_reply_without_order_type_has_no_hint():
    intent = create_intent(stock=None, side=None)
    state = {"order_intent": intent, "order_missing_slots": missing_order_slots(intent)}

    reply = render_order_guardrail_reply(state)

    assert ORDER_TYPE_HINT not in reply


def test_no_user_facing_reply_uses_internal_draft_vocabulary():
    replies = [
        ORDER_TYPE_QUESTION,
        ORDER_TYPE_HINT,
        LIMIT_PRICE_QUESTION,
        ORDER_INTENT_REQUIRED_REPLY,
        UNSUPPORTED_CANCEL_REPLY,
        UNSUPPORTED_MODIFY_REPLY,
        UNSUPPORTED_FULL_BUY_REPLY,
    ]

    assert not any("초안" in reply or "draft" in reply.lower() for reply in replies)


@pytest.mark.parametrize("symbol", ["삼성전자", "5930", "0059301234", "00593a"])
def test_stock_name_is_rejected_in_the_symbol_field(symbol):
    # 모델이 종목명을 코드 자리에 넣으면 다른 종목을 주문할 수 있다.
    # 영문 대문자는 실제 코드에 섞인다(0194M0). 한글·너무 짧거나 긴 것·소문자만 거절한다.
    with pytest.raises(ValidationError):
        create_intent(symbol=symbol)


def test_six_digit_symbol_is_accepted():
    assert create_intent(symbol="005930").symbol == "005930"
