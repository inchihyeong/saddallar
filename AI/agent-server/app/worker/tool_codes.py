"""tool 이름 → 프론트에 노출되는 toolCode·진행 문구 (명세 §16·§21).

MCP tool 이름(`get_stock_quote`)은 내부 구현이고, Java·프론트가 보는 건 여기의
`toolCode` 다. 이름을 분리한 이유 — MCP 가 tool 을 바꿔도 프론트 계약은 그대로다.

🔒 **public-safe 문구만** 둔다 (§20). 종목명·수량·금액·tool 인자를 문구에 끼워 넣지
않는다. "삼성전자 현재가를 조회하고 있습니다" 처럼 종목명을 넣으려면 그 값이 어디서
왔는지(LLM 이 만든 인자) 검증해야 해서, v0.1 은 고정 문구로 간다.

LLM 에게 진행 문구를 짓게 하지 않는다 (§21). 템플릿이 곧 계약이다.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolMessages:
    code: str
    started: str
    completed: str
    failed: str


_UNKNOWN = ToolMessages(
    code="UNKNOWN_TOOL",
    started="정보를 조회하고 있습니다.",
    completed="정보 조회를 완료했습니다.",
    failed="정보 조회에 실패해 다른 정보를 바탕으로 처리하고 있습니다.",
)

# MCP tool 12개 + 뉴스 검색(GMS 웹검색, MCP 아님).
TOOL_MESSAGES: dict[str, ToolMessages] = {
    "search_stock": ToolMessages(
        "STOCK_SEARCH",
        "종목을 찾고 있습니다.",
        "종목 확인을 완료했습니다.",
        "종목을 찾지 못했습니다.",
    ),
    "get_stock_quote": ToolMessages(
        "STOCK_PRICE_LOOKUP",
        "현재가를 조회하고 있습니다.",
        "현재가 조회를 완료했습니다.",
        "현재가 조회에 실패했습니다.",
    ),
    "get_price_history": ToolMessages(
        "PRICE_HISTORY_LOOKUP",
        "가격 추세를 조회하고 있습니다.",
        "가격 추세 조회를 완료했습니다.",
        "가격 추세 조회에 실패했습니다.",
    ),
    "get_account_balance": ToolMessages(
        "ACCOUNT_BALANCE_LOOKUP",
        "계좌 잔고를 조회하고 있습니다.",
        "계좌 잔고 조회를 완료했습니다.",
        "계좌 잔고 조회에 실패했습니다.",
    ),
    "get_holdings": ToolMessages(
        "HOLDINGS_LOOKUP",
        "보유 종목을 조회하고 있습니다.",
        "보유 종목 조회를 완료했습니다.",
        "보유 종목 조회에 실패했습니다.",
    ),
    "get_orderable_qty": ToolMessages(
        "ORDERABLE_QTY_LOOKUP",
        "주문 가능 수량을 확인하고 있습니다.",
        "주문 가능 수량 확인을 완료했습니다.",
        "주문 가능 수량 확인에 실패했습니다.",
    ),
    "analyze_portfolio": ToolMessages(
        "PORTFOLIO_ANALYSIS",
        "포트폴리오를 분석하고 있습니다.",
        "포트폴리오 분석을 완료했습니다.",
        "포트폴리오 분석에 실패했습니다.",
    ),
    "create_order_draft": ToolMessages(
        "ORDER_DRAFT",
        "주문 승인안을 검증하고 있습니다.",
        "주문 승인안 검증을 완료했습니다.",
        "주문 승인안을 만들 수 없습니다.",
    ),
    "get_order_history": ToolMessages(
        "ORDER_HISTORY_LOOKUP",
        "주문 내역을 조회하고 있습니다.",
        "주문 내역 조회를 완료했습니다.",
        "주문 내역 조회에 실패했습니다.",
    ),
    "get_market_index": ToolMessages(
        "MARKET_INDEX_LOOKUP",
        "시장 지수를 조회하고 있습니다.",
        "시장 지수 조회를 완료했습니다.",
        "시장 지수 조회에 실패했습니다.",
    ),
    "get_market_movers": ToolMessages(
        "MARKET_MOVERS_LOOKUP",
        "등락률 상위 종목을 조회하고 있습니다.",
        "등락률 상위 종목 조회를 완료했습니다.",
        "등락률 상위 종목 조회에 실패했습니다.",
    ),
    "get_investment_opinion": ToolMessages(
        "INVESTMENT_OPINION_LOOKUP",
        "증권사 투자의견을 조회하고 있습니다.",
        "증권사 투자의견 조회를 완료했습니다.",
        "증권사 투자의견 조회에 실패했습니다.",
    ),
    "news_search": ToolMessages(
        "NEWS_SEARCH",
        "최근 뉴스를 검색하고 있습니다.",
        "뉴스 검색을 완료했습니다.",
        "뉴스 검색에 실패해 다른 정보를 바탕으로 분석하고 있습니다.",
    ),
}


def messages_for(tool_name: str) -> ToolMessages:
    """모르는 tool 이름이면 일반 문구. 새 tool 이 이벤트를 안 내는 것보다 낫다."""
    return TOOL_MESSAGES.get(tool_name, _UNKNOWN)
