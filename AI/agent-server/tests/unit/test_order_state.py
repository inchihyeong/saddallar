"""주문 Intent와 LangGraph State 계약 테스트."""

import pytest
from pydantic import ValidationError

from app.graph.state import GraphState, OrderIntent


def test_create_order_intent_allows_partial_slots() -> None:
    intent = OrderIntent(
        kind="CREATE",
        origin_utterance="삼성전자 매수해줘",
        stock="삼성전자",
        side="BUY",
    )

    assert intent.quantity is None
    assert intent.order_type is None
    assert intent.price is None


def test_all_quantity_is_preserved_for_follow_up_processing() -> None:
    intent = OrderIntent(
        kind="CREATE",
        origin_utterance="삼성전자 전량 매도해줘",
        stock="삼성전자",
        side="SELL",
        quantity="ALL",
    )

    state: GraphState = {
        "order_intent": intent,
        "order_missing_slots": ("order_type", "price"),
    }

    assert state["order_intent"] is not None
    assert state["order_intent"].quantity == "ALL"
    assert state["order_missing_slots"] == ("order_type", "price")


@pytest.mark.parametrize(("field", "value"), [("quantity", 0), ("price", -1)])
def test_numeric_order_fields_must_be_positive(field: str, value: int) -> None:
    values = {
        "kind": "CREATE",
        "origin_utterance": "삼성전자 주문해줘",
        field: value,
    }

    with pytest.raises(ValidationError):
        OrderIntent.model_validate(values)


def test_unsupported_order_request_has_distinct_intent() -> None:
    cancel = OrderIntent(kind="CANCEL", origin_utterance="방금 주문 취소해줘")
    modify = OrderIntent(kind="MODIFY", origin_utterance="주문 가격 정정해줘")

    assert cancel.kind == "CANCEL"
    assert modify.kind == "MODIFY"


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "CREATE", "origin_utterance": ""},
        {"kind": "DELETE", "origin_utterance": "주문 삭제해줘"},
        {"kind": "CREATE", "origin_utterance": "주문", "side": "HOLD"},
        {"kind": "CREATE", "origin_utterance": "주문", "quantity": "MAX"},
        {"kind": "CREATE", "origin_utterance": "주문", "unexpected": True},
    ],
)
def test_order_intent_rejects_invalid_contract_values(payload) -> None:
    with pytest.raises(ValidationError):
        OrderIntent.model_validate(payload)
