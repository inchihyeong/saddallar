"""MCP 계좌 Tool 결과를 재계산 없이 표시하는 Guardrail 테스트."""

import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.graph.nodes.portfolio_error import PORTFOLIO_ERROR_REPLIES
from app.graph.nodes.portfolio_guardrail import UNKNOWN_PORTFOLIO_REPLY
from app.graph.nodes.portfolio_render import (
    EMPTY_HOLDINGS_REPLY,
    portfolio_render_node,
    portfolio_result_guardrail_node,
    render_portfolio_reply,
    render_portfolio_tool_result,
    should_explain_portfolio,
)
from app.graph.state import PortfolioIntent, PortfolioNarrative, PortfolioSignals

NARRATIVE = PortfolioNarrative(
    overview="상위 종목 비중이 높은 구성으로 확인됩니다.",
    concentration_comment="삼성전자에 쏠림이 두드러집니다.",
    cash_comment="현금 보유는 중간 수준입니다.",
    performance_comment="종목 간 성과 편차가 있습니다.",
    caveats=("업종은 반영하지 않습니다.",),
)
SIGNALS = PortfolioSignals(
    position_count_band="LOW",
    top_weight_band="HIGH",
    heavy_position_band="MODERATE",
    cash_band="MODERATE",
    overall_result="PROFIT",
    spread="MIXED",
)

TOOL_REQUIRED_REPLY = PORTFOLIO_ERROR_REPLIES["TOOL_REQUIRED"]
TOOL_MISMATCH_REPLY = PORTFOLIO_ERROR_REPLIES["TOOL_MISMATCH"]

BALANCE_DATA = {
    "cash": 1000,
    "settlementD1": 1100,
    "settlementD2": 1200,
    "totalEvalAmount": 7000,
    "totalPurchaseAmount": 5500,
    "totalProfitLoss": 1500,
    "netAssetAmount": 6800,
}


def tool_result(name: str, payload: dict) -> ToolMessage:
    return ToolMessage(
        content=json.dumps(payload, ensure_ascii=False),
        tool_call_id="call-1",
        name=name,
    )


def holding(symbol: str, name: str, **overrides) -> dict:
    return {
        "symbol": symbol,
        "name": name,
        "qty": 3,
        "sellableQty": 2,
        "avgPrice": 70000,
        "currentPrice": 71000,
        "evalAmount": 213000,
        "profitLoss": 3000,
        "profitLossRate": 1.43,
        **overrides,
    }


def position(symbol: str, name: str, **overrides) -> dict:
    return {
        "symbol": symbol,
        "name": name,
        "weight": 21.3,
        "evalAmount": 213000,
        "profitLoss": 3000,
        "profitLossRate": 1.43,
        **overrides,
    }


def analysis_data(**overrides) -> dict:
    return {
        "totalEvalAmount": 1000000,
        "cash": 200000,
        "cashRatio": 20.0,
        "totalProfitLoss": 50000,
        "totalProfitLossRate": 5.26,
        "positions": [],
        "topGainer": None,
        "topLoser": None,
        "positionCount": 0,
        **overrides,
    }


def balance_state(message) -> dict:
    return {
        "portfolio_intent": PortfolioIntent(kind="BALANCE", origin_utterance="잔고 알려줘"),
        "messages": [message],
    }


def holdings_state(holdings: list[dict], **intent_fields) -> dict:
    return {
        "portfolio_intent": PortfolioIntent(
            kind="HOLDINGS", origin_utterance="보유 종목 알려줘", **intent_fields
        ),
        "messages": [tool_result("get_holdings", {"ok": True, "data": {"holdings": holdings}})],
    }


def analysis_state(data: dict) -> dict:
    return {
        "portfolio_intent": PortfolioIntent(
            kind="ANALYSIS", origin_utterance="포트폴리오 분석해줘"
        ),
        "messages": [tool_result("analyze_portfolio", {"ok": True, "data": data})],
    }


SAMSUNG = holding("005930", "삼성전자")
HYNIX = holding(
    "000660",
    "SK하이닉스",
    qty=1,
    sellableQty=1,
    avgPrice=200000,
    currentPrice=205000,
    evalAmount=205000,
    profitLoss=5000,
    profitLossRate=2.5,
)


def test_unresolved_intent_never_reaches_the_renderer_output():
    state = {
        "portfolio_intent": PortfolioIntent(kind="UNKNOWN", origin_utterance="내 계좌 괜찮아?"),
        "messages": [],
    }

    result = render_portfolio_tool_result(state)

    assert result.reply == UNKNOWN_PORTFOLIO_REPLY
    assert result.error is None


def test_balance_result_is_rendered_without_derived_calculation():
    state = balance_state(tool_result("get_account_balance", {"ok": True, "data": BALANCE_DATA}))

    result = render_portfolio_tool_result(state)

    assert result.error is None
    assert "예수금: 1,000원" in result.reply
    assert "총 평가금액: 7,000원" in result.reply
    assert "순자산: 6,800원" in result.reply
    assert "8,000원" not in result.reply  # 예수금과 평가금액을 더한 값을 만들지 않는다.
    assert "실제 주문 가능 금액과 다를 수 있습니다" in result.reply


@pytest.mark.parametrize(
    "data",
    [
        {**BALANCE_DATA, "cash": "1000"},
        {**BALANCE_DATA, "cash": True},
        {**BALANCE_DATA, "cash": None},
        {key: value for key, value in BALANCE_DATA.items() if key != "netAssetAmount"},
    ],
    ids=["string", "bool", "null", "missing"],
)
def test_incomplete_balance_result_is_not_rendered(data):
    state = balance_state(tool_result("get_account_balance", {"ok": True, "data": data}))

    result = render_portfolio_tool_result(state)

    assert result.reply == TOOL_REQUIRED_REPLY
    assert result.error == "TOOL_REQUIRED"


def test_specific_holding_is_selected_without_recalculating_values():
    reply = render_portfolio_tool_result(
        holdings_state([SAMSUNG, HYNIX], stock="삼성전자")
    ).reply

    assert reply.splitlines()[0] == "보유 종목입니다."
    assert "삼성전자(005930)" in reply
    assert "보유 3주 · 매도 가능 2주" in reply
    assert "SK하이닉스" not in reply


def test_holding_can_be_selected_by_symbol_only():
    reply = render_portfolio_tool_result(holdings_state([SAMSUNG, HYNIX], symbol="000660")).reply

    assert reply.splitlines()[0] == "보유 종목입니다."
    assert "SK하이닉스(000660)" in reply
    assert "삼성전자" not in reply


def test_conflicting_stock_and_symbol_do_not_select_other_holding():
    # 삼성전자 요청에 모델이 SK하이닉스 종목코드를 잘못 채운 경우다.
    reply = render_portfolio_tool_result(
        holdings_state([SAMSUNG, HYNIX], stock="삼성전자", symbol="000660")
    ).reply

    assert reply.splitlines()[0] == (
        "요청하신 종목(삼성전자, 000660)과 정확히 일치하는 보유 종목이 없어 "
        "전체 보유 종목을 보여드립니다."
    )
    assert "삼성전자(005930)" in reply
    assert "SK하이닉스(000660)" in reply


def test_partial_stock_name_shows_all_holdings_instead_of_denying_ownership():
    reply = render_portfolio_tool_result(holdings_state([SAMSUNG, HYNIX], stock="삼성")).reply

    assert reply.startswith("요청하신 종목(삼성)과 정확히 일치하는 보유 종목이 없어")
    assert "삼성전자(005930)" in reply
    assert "SK하이닉스(000660)" in reply


@pytest.mark.parametrize("intent_fields", [{}, {"stock": "삼성전자"}], ids=["all", "specific"])
def test_empty_holdings_is_normal_state(intent_fields):
    result = render_portfolio_tool_result(holdings_state([], **intent_fields))

    assert result.reply == EMPTY_HOLDINGS_REPLY
    assert result.error is None


def test_malformed_holding_blocks_rendering():
    state = holdings_state([SAMSUNG, holding("000660", "SK하이닉스", qty="1")])

    result = render_portfolio_tool_result(state)

    assert result.reply == TOOL_REQUIRED_REPLY
    assert result.error == "TOOL_REQUIRED"


def test_analysis_uses_only_server_supplied_aggregates():
    reply = render_portfolio_tool_result(analysis_state(analysis_data())).reply

    assert "현금 비중 20.0%" in reply
    assert "총 평가손익: 50,000원 (5.26%)" in reply


def test_analysis_renders_positions_and_ranked_positions_as_returned():
    samsung = position("005930", "삼성전자")
    hynix = position(
        "000660",
        "SK하이닉스",
        weight=20.5,
        evalAmount=205000,
        profitLoss=5000,
        profitLossRate=2.5,
    )
    data = analysis_data(
        positions=[samsung, hynix],
        topGainer=hynix,
        topLoser=samsung,
        positionCount=2,
    )

    lines = render_portfolio_tool_result(analysis_state(data)).reply.splitlines()

    samsung_line = "삼성전자(005930): 비중 21.3%, 평가금액 213,000원, 손익 3,000원 (1.43%)"
    hynix_line = "SK하이닉스(000660): 비중 20.5%, 평가금액 205,000원, 손익 5,000원 (2.5%)"
    assert "보유 종목 수: 2개" in lines
    assert f"- {samsung_line}" in lines
    assert f"- {hynix_line}" in lines
    assert f"최고 수익 종목: {hynix_line}" in lines
    assert f"최저 수익 종목: {samsung_line}" in lines


def test_single_position_is_ranked_once():
    only = position("005930", "삼성전자", weight=80.0)
    data = analysis_data(
        positions=[only],
        topGainer=dict(only),
        topLoser=dict(only),
        positionCount=1,
    )

    lines = render_portfolio_tool_result(analysis_state(data)).reply.splitlines()

    assert [line for line in lines if "수익 종목:" in line] == [
        "최고·최저 수익 종목: 삼성전자(005930): 비중 80.0%, 평가금액 213,000원, "
        "손익 3,000원 (1.43%)"
    ]


@pytest.mark.parametrize(
    "overrides",
    [
        {"positions": [position("005930", "삼성전자", weight=None)], "positionCount": 1},
        {"positions": None},
        {"positions": ["삼성전자"], "positionCount": 1},
        {"topGainer": {"symbol": "005930", "name": "삼성전자"}},
        {"cashRatio": "20.0"},
    ],
    ids=[
        "position-field",
        "positions-missing",
        "position-not-object",
        "ranked-field",
        "aggregate-type",
    ],
)
def test_incomplete_analysis_result_is_not_rendered(overrides):
    result = render_portfolio_tool_result(analysis_state(analysis_data(**overrides)))

    assert result.reply == TOOL_REQUIRED_REPLY
    assert result.error == "TOOL_REQUIRED"


def test_mismatched_tool_result_is_rejected():
    state = {
        "portfolio_intent": PortfolioIntent(kind="ANALYSIS", origin_utterance="분석해줘"),
        "messages": [tool_result("get_holdings", {"ok": True, "data": {"holdings": []}})],
    }

    result = render_portfolio_tool_result(state)

    assert result.reply == TOOL_MISMATCH_REPLY
    assert result.error == "TOOL_MISMATCH"


def test_malformed_result_is_rejected():
    state = balance_state(
        ToolMessage(content="not-json", tool_call_id="call-1", name="get_account_balance")
    )

    result = render_portfolio_tool_result(state)

    assert result.reply == TOOL_REQUIRED_REPLY
    assert result.error == "TOOL_REQUIRED"


def test_mcp_error_message_is_shown_instead_of_a_generic_reply():
    state = balance_state(
        tool_result(
            "get_account_balance",
            {"ok": False, "error": {"message": "계좌 조회에 실패했습니다."}},
        )
    )

    result = render_portfolio_tool_result(state)

    assert result.reply == "계좌 조회에 실패했습니다."
    assert result.error == "TOOL_FAILED"


@pytest.mark.parametrize(
    "message",
    [
        tool_result("get_account_balance", {"ok": False, "error": {"code": "INTERNAL"}}),
        ToolMessage(
            content="Error: get_account_balance is not a valid tool, try one of [].",
            tool_call_id="call-1",
            name="get_account_balance",
            status="error",
        ),
        AIMessage(content="계좌 잔고는 1억 원입니다."),
    ],
    ids=["error-without-message", "tool-node-error", "no-tool-result"],
)
def test_unverifiable_result_falls_back_to_safe_reply(message):
    result = render_portfolio_tool_result(balance_state(message))

    assert result.reply == TOOL_REQUIRED_REPLY
    assert result.error == "TOOL_REQUIRED"


async def test_result_node_stores_figures_and_failure_cause_without_replying():
    ok_state = balance_state(
        tool_result("get_account_balance", {"ok": True, "data": BALANCE_DATA})
    )
    bad_state = balance_state(
        ToolMessage(content="not-json", tool_call_id="call-1", name="get_account_balance")
    )

    rendered = await portfolio_result_guardrail_node(ok_state)
    rejected = await portfolio_result_guardrail_node(bad_state)

    # 응답은 정성 설명까지 끝난 뒤 portfolio_render_node가 만든다.
    assert "messages" not in rendered
    assert rendered["portfolio_error"] is None
    assert "예수금: 1,000원" in rendered["portfolio_figures"]
    # 계좌 요약에는 설명할 구성이 없으므로 신호를 만들지 않는다.
    assert rendered["portfolio_signals"] is None
    assert rejected["portfolio_error"] == "TOOL_REQUIRED"
    assert rejected["portfolio_figures"] == TOOL_REQUIRED_REPLY


async def test_result_node_clears_the_previous_turn_narrative():
    state = analysis_state(analysis_data())
    state["portfolio_narrative"] = NARRATIVE

    result = await portfolio_result_guardrail_node(state)

    assert result["portfolio_narrative"] is None


def test_only_verified_analysis_results_reach_the_narrative_model():
    figures = {"portfolio_figures": "총 평가금액: 1원"}
    signals = SIGNALS

    assert should_explain_portfolio({**figures, "portfolio_signals": signals}) is True
    assert should_explain_portfolio({**figures, "portfolio_signals": None}) is False
    assert (
        should_explain_portfolio(
            {**figures, "portfolio_signals": signals, "portfolio_error": "TOOL_REQUIRED"}
        )
        is False
    )


def test_reply_puts_verified_figures_before_the_narrative():
    reply = render_portfolio_reply(
        {"portfolio_figures": "총 평가금액: 10,000,000원", "portfolio_narrative": NARRATIVE}
    )
    lines = reply.splitlines()

    assert lines[0] == "총 평가금액: 10,000,000원"
    assert "구성 요약" in lines
    assert "집중도" in lines
    assert "현금" in lines
    assert "성과 편차" in lines
    assert "- 업종은 반영하지 않습니다." in lines
    # 수치는 코드가 만든 첫 줄에만 있어야 한다.
    assert reply.index("10,000,000원") < reply.index("구성 요약")


def test_reply_omits_sections_the_model_left_out():
    narrative = NARRATIVE.model_copy(update={"cash_comment": None})

    lines = render_portfolio_reply(
        {"portfolio_figures": "총 평가금액: 1원", "portfolio_narrative": narrative}
    ).splitlines()

    assert "현금" not in lines
    assert "집중도" in lines


def test_narrative_failure_keeps_the_verified_figures():
    reply = render_portfolio_reply(
        {
            "portfolio_figures": "총 평가금액: 10,000,000원",
            "portfolio_error": "NARRATIVE_FAILED",
            "portfolio_narrative": None,
        }
    )

    assert reply.startswith("총 평가금액: 10,000,000원")
    assert PORTFOLIO_ERROR_REPLIES["NARRATIVE_FAILED"] in reply


@pytest.mark.parametrize("code", ["TOOL_REQUIRED", "TOOL_MISMATCH", "TOOL_FAILED"])
def test_rejected_result_is_not_decorated_with_a_narrative(code):
    reply = render_portfolio_reply(
        {
            "portfolio_figures": PORTFOLIO_ERROR_REPLIES[code],
            "portfolio_error": code,
            "portfolio_narrative": NARRATIVE,
        }
    )

    assert reply == PORTFOLIO_ERROR_REPLIES[code]


def test_missing_figures_fall_back_to_a_safe_reply():
    assert render_portfolio_reply({}) == TOOL_REQUIRED_REPLY


async def test_render_node_emits_a_single_reply_without_tool_calls():
    result = await portfolio_render_node(
        {"portfolio_figures": "총 평가금액: 1원", "portfolio_narrative": NARRATIVE}
    )

    [message] = result["messages"]
    assert message.text.startswith("총 평가금액: 1원")
    assert not message.tool_calls
