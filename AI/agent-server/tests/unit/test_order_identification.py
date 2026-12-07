"""주문 대상 종목 확정과 되묻기 테스트."""

import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.graph.nodes.order_identification import (
    ORDER_SEARCH_FAILED_REPLY,
    has_resolved_order_stock,
    order_search_result_node,
    order_search_tool_call_node,
    order_user_symbol_node,
    render_order_identification_reply,
)
from app.graph.state import GraphState, OrderIntent

SAMSUNG = {"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}
SAMSUNG_PREF = {"symbol": "005935", "name": "삼성전자우", "market": "KOSPI"}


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


def search_result(results: list[dict]) -> ToolMessage:
    return ToolMessage(
        content=json.dumps({"ok": True, "data": {"results": results}}, ensure_ascii=False),
        tool_call_id="call-1",
        name="search_stock",
    )


async def resolve(results: list[dict], **intent_fields) -> dict:
    order_intent = intent(**intent_fields)
    state: GraphState = {
        "order_intent": order_intent,
        "messages": [search_result(results)],
    }
    return await order_search_result_node(state)


async def test_search_call_is_built_from_the_stock_name_without_an_llm():
    result = await order_search_tool_call_node({"order_intent": intent()})

    [message] = result["messages"]
    assert isinstance(message, AIMessage)
    [call] = message.tool_calls
    assert call["name"] == "search_stock"
    assert call["args"]["query"] == "삼성전자"
    # 이전 턴에 확정한 종목이 남아 있으면 안 된다.
    assert result["order_resolved_stock"] is None
    assert result["order_identification_status"] == "SEARCH_REQUIRED"


async def test_search_call_requires_a_stock_name():
    with pytest.raises(ValueError):
        await order_search_tool_call_node({"order_intent": intent(stock=None)})


async def test_exact_name_match_resolves_the_stock():
    result = await resolve([SAMSUNG])

    assert result["order_identification_status"] == "RESOLVED"
    assert result["order_resolved_stock"].symbol == "005930"
    assert result["order_resolved_stock"].source == "SEARCH_RESULT"
    assert has_resolved_order_stock(result) is True


async def test_multiple_matches_stay_ambiguous_instead_of_picking_one():
    result = await resolve([SAMSUNG, SAMSUNG_PREF], stock="삼성")

    assert result["order_identification_status"] == "AMBIGUOUS"
    assert result["order_resolved_stock"] is None
    assert has_resolved_order_stock(result) is False


async def test_empty_result_is_not_found():
    result = await resolve([])

    assert result["order_identification_status"] == "NOT_FOUND"
    assert result["order_resolved_stock"] is None


async def test_name_and_symbol_pointing_at_different_stocks_is_a_mismatch():
    result = await resolve([SAMSUNG, SAMSUNG_PREF], stock="삼성전자", symbol="005935")

    assert result["order_identification_status"] == "MISMATCH"
    assert result["order_resolved_stock"] is None


async def test_name_and_symbol_agreeing_resolves():
    result = await resolve([SAMSUNG, SAMSUNG_PREF], stock="삼성전자", symbol="005930")

    assert result["order_identification_status"] == "RESOLVED"
    assert result["order_resolved_stock"].symbol == "005930"


async def test_user_supplied_symbol_resolves_without_a_search():
    result = await order_user_symbol_node({"order_intent": intent(stock=None, symbol="005930")})

    assert result["order_identification_status"] == "RESOLVED"
    assert result["order_resolved_stock"].symbol == "005930"
    assert result["order_resolved_stock"].source == "USER_SYMBOL"


def test_ambiguous_reply_lists_the_candidates_for_the_user_to_choose():
    from app.graph.state import StockSearchCandidate

    state = {
        "order_intent": intent(stock="삼성"),
        "order_identification_status": "AMBIGUOUS",
        "order_search_candidates": (
            StockSearchCandidate.model_validate(SAMSUNG),
            StockSearchCandidate.model_validate(SAMSUNG_PREF),
        ),
    }

    reply = render_order_identification_reply(state)

    assert "어느 종목으로 주문할지" in reply
    assert "- 삼성전자(005930)" in reply
    assert "- 삼성전자우(005935)" in reply


def test_not_found_reply_suggests_how_to_retry():
    state = {"order_intent": intent(stock="없는종목"), "order_identification_status": "NOT_FOUND"}

    reply = render_order_identification_reply(state)

    assert "일치하는 종목을 찾지 못했습니다" in reply
    assert "종목코드" in reply


def test_search_failure_shows_the_mcp_message_when_present():
    state = {
        "order_intent": intent(),
        "order_identification_status": "SEARCH_FAILED",
        "order_identification_error": "종목 검색 서비스가 일시적으로 중단됐습니다.",
    }
    without_message = {
        "order_intent": intent(),
        "order_identification_status": "SEARCH_FAILED",
        "order_identification_error": None,
    }

    assert render_order_identification_reply(state) == (
        "종목 검색 서비스가 일시적으로 중단됐습니다."
    )
    assert render_order_identification_reply(without_message) == ORDER_SEARCH_FAILED_REPLY
