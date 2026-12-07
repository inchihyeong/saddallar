"""검증한 계좌 Tool 결과를 LLM 재계산 없이 사용자 응답으로 바꾼다.

금액·수량·비중·손익·수익률은 MCP가 반환한 값을 문자열 형식으로만 바꾸어 표시하며,
합산·차감·곱셈·나눗셈·반올림은 수행하지 않는다.
"""

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

from app.clients.mcp import PORTFOLIO_INTENT_TOOL_NAME
from app.graph.nodes.portfolio_error import PORTFOLIO_ERROR_REPLIES
from app.graph.nodes.portfolio_guardrail import UNKNOWN_PORTFOLIO_REPLY
from app.graph.nodes.portfolio_signals import extract_portfolio_signals
from app.graph.nodes.reply_source import fixed_reply
from app.graph.state import (
    GraphState,
    PortfolioErrorCode,
    PortfolioIntent,
    PortfolioNarrative,
    PortfolioSignals,
)

logger = logging.getLogger(__name__)

EMPTY_HOLDINGS_REPLY = "보유 종목이 없습니다."

BALANCE_NUMERIC_FIELDS = {
    "cash",
    "settlementD1",
    "settlementD2",
    "totalEvalAmount",
    "totalPurchaseAmount",
    "totalProfitLoss",
    "netAssetAmount",
}
HOLDING_NUMERIC_FIELDS = {
    "qty",
    "sellableQty",
    "avgPrice",
    "currentPrice",
    "evalAmount",
    "profitLoss",
    "profitLossRate",
}
ANALYSIS_NUMERIC_FIELDS = {
    "totalEvalAmount",
    "cash",
    "cashRatio",
    "totalProfitLoss",
    "totalProfitLossRate",
    "positionCount",
}
POSITION_NUMERIC_FIELDS = {
    "weight",
    "evalAmount",
    "profitLoss",
    "profitLossRate",
}

# HOLDINGS는 항목별로 검증하므로 data 최상위에 요구할 숫자 필드가 없다.
REQUIRED_NUMERIC_FIELDS: dict[str, set[str]] = {
    "BALANCE": BALANCE_NUMERIC_FIELDS,
    "HOLDINGS": set(),
    "ANALYSIS": ANALYSIS_NUMERIC_FIELDS,
}


@dataclass(frozen=True)
class PortfolioRenderResult:
    """표시할 수치 문구와, 로그·상태에 남길 실패 원인 및 구성 신호."""

    reply: str
    error: PortfolioErrorCode | None = None
    signals: PortfolioSignals | None = None


class PortfolioResultError(RuntimeError):
    """계좌 Tool 결과가 표시 계약을 지키지 않음."""

    def __init__(self, code: PortfolioErrorCode, reply: str | None = None) -> None:
        self.code = code
        self.reply = reply or PORTFOLIO_ERROR_REPLIES[code]
        super().__init__(self.reply)


def _tool_payload(message: ToolMessage) -> dict[str, Any] | None:
    content = message.content
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
        except (TypeError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    if isinstance(content, Mapping):
        return dict(content)
    if isinstance(content, list) and len(content) == 1:
        item = content[0]
        if isinstance(item, Mapping) and item.get("type") == "text":
            text = item.get("text")
            if isinstance(text, str):
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    return None
                return parsed if isinstance(parsed, dict) else None
    return None


def _money(value: Any) -> str:
    return f"{value:,}원" if isinstance(value, int) else f"{value}원"


def _rate(value: Any) -> str:
    return f"{value}%"


def _has_numeric_fields(data: Mapping[str, Any], fields: set[str]) -> bool:
    return all(
        isinstance(data.get(field), (int, float)) and not isinstance(data.get(field), bool)
        for field in fields
    )


def _require_numeric_fields(data: Mapping[str, Any], fields: set[str]) -> None:
    if not _has_numeric_fields(data, fields):
        raise PortfolioResultError("TOOL_REQUIRED")


def _render_balance(data: Mapping[str, Any]) -> str:
    return "\n".join(
        [
            f"예수금: {_money(data.get('cash'))}",
            f"D+1 결제 예정 금액: {_money(data.get('settlementD1'))}",
            f"D+2 결제 예정 금액: {_money(data.get('settlementD2'))}",
            f"총 평가금액: {_money(data.get('totalEvalAmount'))}",
            f"총 매입금액: {_money(data.get('totalPurchaseAmount'))}",
            f"총 평가손익: {_money(data.get('totalProfitLoss'))}",
            f"순자산: {_money(data.get('netAssetAmount'))}",
            "예수금은 실제 주문 가능 금액과 다를 수 있습니다.",
        ]
    )


def _holding_lines(holding: Mapping[str, Any]) -> list[str]:
    name = holding.get("name") or "종목명 없음"
    symbol = holding.get("symbol") or "코드 없음"
    return [
        f"{name}({symbol})",
        f"  보유 {holding.get('qty')}주 · 매도 가능 {holding.get('sellableQty')}주",
        f"  평균단가 {_money(holding.get('avgPrice'))} · "
        f"현재가 {_money(holding.get('currentPrice'))}",
        f"  평가금액 {_money(holding.get('evalAmount'))} · "
        f"평가손익 {_money(holding.get('profitLoss'))} ({_rate(holding.get('profitLossRate'))})",
    ]


def _matching_holdings(
    holdings: Sequence[Mapping[str, Any]], intent: PortfolioIntent
) -> list[Mapping[str, Any]]:
    """사용자가 지목한 종목명과 종목코드가 모두 정확히 일치하는 보유 종목만 고른다.

    둘 중 하나만 우선하면 모델이 잘못 채운 종목코드가 다른 보유 종목을 가리킬 때
    요청하지 않은 종목을 보여주게 되므로, 둘이 어긋나면 어느 종목도 고르지 않는다.
    """
    return [
        item
        for item in holdings
        if (intent.symbol is None or item.get("symbol") == intent.symbol)
        and (intent.stock is None or item.get("name") == intent.stock)
    ]


def _render_holdings(data: Mapping[str, Any], intent: PortfolioIntent) -> str:
    raw_holdings = data.get("holdings")
    if not isinstance(raw_holdings, list):
        raise PortfolioResultError("TOOL_REQUIRED")
    for item in raw_holdings:
        if not isinstance(item, Mapping):
            raise PortfolioResultError("TOOL_REQUIRED")
        _require_numeric_fields(item, HOLDING_NUMERIC_FIELDS)
    if not raw_holdings:
        return EMPTY_HOLDINGS_REPLY

    holdings = _matching_holdings(raw_holdings, intent)
    if holdings:
        lines = ["보유 종목입니다."]
    else:
        # 유사 문자열로 보정하면 다른 종목을 보여줄 수 있고 미보유로 단정하면 오답이 될 수
        # 있으므로, 전체 목록을 보여 사용자가 직접 확인하게 한다.
        target = ", ".join(value for value in (intent.stock, intent.symbol) if value)
        lines = [
            f"요청하신 종목({target})과 정확히 일치하는 보유 종목이 없어 "
            "전체 보유 종목을 보여드립니다."
        ]
        holdings = raw_holdings
    for holding in holdings:
        lines.extend(_holding_lines(holding))
    return "\n".join(lines)


def _position_line(position: Mapping[str, Any]) -> str:
    name = position.get("name") or "종목명 없음"
    symbol = position.get("symbol") or "코드 없음"
    return (
        f"- {name}({symbol}): 비중 {_rate(position.get('weight'))}, "
        f"평가금액 {_money(position.get('evalAmount'))}, "
        f"손익 {_money(position.get('profitLoss'))} "
        f"({_rate(position.get('profitLossRate'))})"
    )


def _render_analysis(data: Mapping[str, Any]) -> str:
    positions = data.get("positions")
    if not isinstance(positions, list):
        raise PortfolioResultError("TOOL_REQUIRED")
    for item in positions:
        if not isinstance(item, Mapping):
            raise PortfolioResultError("TOOL_REQUIRED")
        _require_numeric_fields(item, POSITION_NUMERIC_FIELDS)
    for rank_field in ("topGainer", "topLoser"):
        ranked = data.get(rank_field)
        if ranked is None:
            continue
        if not isinstance(ranked, Mapping):
            raise PortfolioResultError("TOOL_REQUIRED")
        _require_numeric_fields(ranked, POSITION_NUMERIC_FIELDS)

    lines = [
        f"총 평가금액: {_money(data.get('totalEvalAmount'))}",
        f"예수금: {_money(data.get('cash'))} (현금 비중 {_rate(data.get('cashRatio'))})",
        f"총 평가손익: {_money(data.get('totalProfitLoss'))} "
        f"({_rate(data.get('totalProfitLossRate'))})",
        f"보유 종목 수: {data.get('positionCount')}개",
    ]
    if positions:
        lines.append("종목별 현황:")
        lines.extend(_position_line(item) for item in positions)
    top_gainer = data.get("topGainer")
    top_loser = data.get("topLoser")
    if isinstance(top_gainer, Mapping) and top_gainer == top_loser:
        # 보유 종목이 하나면 최고·최저 수익 종목이 같으므로 한 번만 표시한다.
        lines.append(f"최고·최저 수익 종목: {_position_line(top_gainer)[2:]}")
    else:
        if isinstance(top_gainer, Mapping):
            lines.append(f"최고 수익 종목: {_position_line(top_gainer)[2:]}")
        if isinstance(top_loser, Mapping):
            lines.append(f"최저 수익 종목: {_position_line(top_loser)[2:]}")
    return "\n".join(lines)


def _tool_result_data(state: GraphState, intent: PortfolioIntent) -> Mapping[str, Any]:
    """마지막 메시지가 요청한 Tool의 정상 응답인지 확인하고 data를 꺼낸다."""
    last_message = state["messages"][-1]
    if not isinstance(last_message, ToolMessage):
        raise PortfolioResultError("TOOL_REQUIRED")
    expected_name = PORTFOLIO_INTENT_TOOL_NAME[intent.kind]
    if last_message.name != expected_name:
        raise PortfolioResultError("TOOL_MISMATCH")

    payload = _tool_payload(last_message)
    if payload is None:
        raise PortfolioResultError("TOOL_REQUIRED")
    if payload.get("ok") is False:
        error = payload.get("error")
        if isinstance(error, Mapping) and isinstance(error.get("message"), str):
            # MCP가 만든 안전한 문구이므로 일반 문구로 덮어쓰지 않는다.
            raise PortfolioResultError("TOOL_FAILED", error["message"])
        raise PortfolioResultError("TOOL_REQUIRED")

    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise PortfolioResultError("TOOL_REQUIRED")
    _require_numeric_fields(data, REQUIRED_NUMERIC_FIELDS[intent.kind])
    return data


def render_portfolio_tool_result(state: GraphState) -> PortfolioRenderResult:
    """MCP가 계산한 값만 결정적으로 표시하고 LLM 재계산을 거치지 않는다."""
    intent = state.get("portfolio_intent")
    if intent is None or intent.kind == "UNKNOWN":
        # 그래프가 Tool 호출 없이 여기까지 올 수 없으므로 조립이 어긋난 상태다.
        logger.warning("portfolio result reached without a resolved intent")
        return PortfolioRenderResult(UNKNOWN_PORTFOLIO_REPLY)

    try:
        data = _tool_result_data(state, intent)
        if intent.kind == "BALANCE":
            reply = _render_balance(data)
        elif intent.kind == "HOLDINGS":
            reply = _render_holdings(data, intent)
        else:
            reply = _render_analysis(data)
    except PortfolioResultError as exc:
        logger.warning(
            "portfolio tool result rejected (kind=%s, code=%s)", intent.kind, exc.code
        )
        return PortfolioRenderResult(exc.reply, exc.code)
    signals = extract_portfolio_signals(data) if intent.kind == "ANALYSIS" else None
    return PortfolioRenderResult(reply, signals=signals)


async def portfolio_result_guardrail_node(state: GraphState) -> dict[str, Any]:
    """Tool 결과를 검증해 표시할 수치와 구성 신호만 남긴다.

    사용자 응답은 정성 설명 단계까지 끝난 뒤 portfolio_render_node가 만든다.
    """
    result = render_portfolio_tool_result(state)
    return {
        "portfolio_figures": result.reply,
        "portfolio_error": result.error,
        "portfolio_signals": result.signals,
        # 체크포인터에 남은 이전 턴의 설명을 이번 응답에 재사용하지 않는다.
        "portfolio_narrative": None,
    }


def should_explain_portfolio(state: GraphState) -> bool:
    """검증을 통과한 포트폴리오 집계에만 정성 설명 모델을 붙인다."""
    return state.get("portfolio_error") is None and state.get("portfolio_signals") is not None


def _narrative_lines(narrative: PortfolioNarrative) -> list[str]:
    lines = ["", "구성 요약", narrative.overview]
    for heading, comment in (
        ("집중도", narrative.concentration_comment),
        ("현금", narrative.cash_comment),
        ("성과 편차", narrative.performance_comment),
    ):
        if comment is not None:
            lines.extend(["", heading, comment])
    lines.extend(["", "참고"])
    lines.extend(f"- {caveat}" for caveat in narrative.caveats)
    return lines


def render_portfolio_reply(state: GraphState) -> str:
    """검증된 수치를 먼저 보여주고 정성 설명을 뒤에 붙인다."""
    figures = state.get("portfolio_figures")
    error = state.get("portfolio_error")
    if figures is None:
        return PORTFOLIO_ERROR_REPLIES["TOOL_REQUIRED"]
    if error is not None and error != "NARRATIVE_FAILED":
        # 검증에 실패한 결과는 figures 자리에 이미 안내 문구가 들어 있다.
        return figures

    lines = [figures]
    narrative = state.get("portfolio_narrative")
    if narrative is not None:
        lines.extend(_narrative_lines(narrative))
    elif error == "NARRATIVE_FAILED":
        lines.extend(["", PORTFOLIO_ERROR_REPLIES["NARRATIVE_FAILED"]])
    return "\n".join(lines)


async def portfolio_render_node(state: GraphState) -> dict[str, list[AIMessage]]:
    """검증된 수치와 정성 설명을 하나의 사용자 응답으로 합친다."""
    reply = render_portfolio_reply(state)
    # 정성 설명은 LLM이 썼으므로 최종 가드레일 판정을 받는다. 수치만 있으면 코드가 만든 답변이다.
    if state.get("portfolio_narrative") is not None:
        return {"messages": [AIMessage(content=reply)]}
    return {"messages": [fixed_reply(reply)]}
