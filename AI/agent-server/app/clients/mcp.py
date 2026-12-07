"""MCP Tool 로딩과 요청별 인증 컨텍스트 전달."""

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.interceptors import MCPToolCallRequest, MCPToolCallResult

from app.config import Settings, get_settings
from app.graph.state import Feature, OrderIntentKind, PortfolioIntentKind, RequestContext
from app.schemas import Env
from app.worker.progress import report_tool_progress

logger = logging.getLogger(__name__)

# MCP 명세 v1.2의 전체 Tool. 하나라도 사라지면 계약 불일치로 본다.
REQUIRED_TOOL_NAMES = frozenset(
    {
        "search_stock",
        "get_stock_quote",
        "get_price_history",
        "get_account_balance",
        "get_holdings",
        "get_orderable_qty",
        "analyze_portfolio",
        "create_order_draft",
        "get_order_history",
        "get_market_index",
        "get_market_movers",
        "get_investment_opinion",
    }
)

FEATURE_TOOL_NAMES: dict[Feature, frozenset[str]] = {
    "general": frozenset(),
    "finance_education": frozenset(),
    "unsupported": frozenset(),
    "order": frozenset(
        {
            "create_order_draft",
            "get_order_history",
            "get_orderable_qty",
            "get_stock_quote",
            "search_stock",
        }
    ),
    "stock_analysis": frozenset(
        {
            "get_stock_quote",
            "get_price_history",
            "get_investment_opinion",
            "search_stock",
        }
    ),
    "portfolio": frozenset(
        {
            "analyze_portfolio",
            "get_holdings",
            "get_account_balance",
        }
    ),
    "insight": frozenset(
        {
            "get_market_index",
            "get_market_movers",
            "get_investment_opinion",
            "search_stock",
        }
    ),
    # 뉴스는 MCP가 아니라 GMS 웹 검색으로 기사를 가져오므로 Tool이 없다.
    "news": frozenset(),
}

# 종목 식별 단계에는 시세·추세·투자의견 Tool을 노출하지 않는다. 사용자가 말한
# 종목명을 코드로 바꾸는 search_stock만 별도 ToolNode에 바인딩한다.
STOCK_IDENTIFICATION_TOOL_NAMES = frozenset({"search_stock"})

# 시세와 기본정보는 KIS의 같은 응답에서 오므로 get_stock_quote 하나로 조회한다.
# 추세·투자의견 Tool은 후속 단계에서 별도로 바인딩한다.
STOCK_QUOTE_TOOL_NAMES = frozenset({"get_stock_quote"})

# 기간 추세와 증권사 투자의견은 각각 전용 MCP Tool에서 조회한다. 전체 종목 분석
# ToolNode는 시세 Tool까지 합친 세 Tool만 받아 다른 기능 Tool 호출을 차단한다.
STOCK_TREND_OPINION_TOOL_NAMES = frozenset(
    {"get_price_history", "get_investment_opinion"}
)
STOCK_ANALYSIS_DATA_TOOL_NAMES = STOCK_QUOTE_TOOL_NAMES | STOCK_TREND_OPINION_TOOL_NAMES

# 주문 Intent가 명시된 뒤에는 해당 요청에 필요한 최소 Tool만 LLM에 노출한다.
# UNKNOWN과 지원하지 않는 취소·정정 요청에는 주문 승인안 생성 Tool을 주지 않는다.
ORDER_INTENT_TOOL_NAMES: dict[OrderIntentKind, frozenset[str]] = {
    # 주문 생성은 코드가 종목을 확정하고 승인안 Tool을 직접 호출하므로 Agent에는
    # 승인안 Tool을 주지 않는다. 배선이 어긋나 Agent로 흘러도 LLM이 주문을 만들 수 없다.
    "CREATE": frozenset(
        {
            "get_orderable_qty",
            "get_stock_quote",
            "search_stock",
        }
    ),
    "HISTORY": frozenset({"get_order_history"}),
    "ORDERABLE": frozenset({"get_orderable_qty", "search_stock"}),
    "CANCEL": frozenset({"get_order_history"}),
    "MODIFY": frozenset({"get_order_history"}),
    "UNKNOWN": frozenset(
        {
            "get_order_history",
            "get_orderable_qty",
            "get_stock_quote",
            "search_stock",
        }
    ),
}

# 결정적 주문 생성 단계에는 승인안 Tool 하나만 노출한다. 코드가 인자를 모두
# 확정해 호출하므로 조회 Tool이 끼어들 여지를 두지 않는다.
ORDER_DRAFT_TOOL_NAMES = frozenset({"create_order_draft"})

# 포트폴리오 수치는 서로 다른 의미를 가지므로 Intent마다 한 Tool만 호출한다.
# UNKNOWN은 계좌 전체를 불필요하게 조회하지 않도록 Tool을 두지 않는다.
PORTFOLIO_INTENT_TOOL_NAME: dict[PortfolioIntentKind, str | None] = {
    "BALANCE": "get_account_balance",
    "HOLDINGS": "get_holdings",
    "ANALYSIS": "analyze_portfolio",
    "UNKNOWN": None,
}


class MCPUnavailableError(RuntimeError):
    """MCP 서버 연결 또는 tools/list 로딩 실패."""


class MCPToolContractError(RuntimeError):
    """필수 MCP Tool이 tools/list에서 누락됨."""


class MCPContextError(RuntimeError):
    """Tool 호출에 필요한 요청 컨텍스트가 없음."""


def _context_value(context: object, name: str) -> Any:
    if isinstance(context, Mapping):
        return context.get(name)
    return getattr(context, name, None)


async def inject_context_headers(
    request: MCPToolCallRequest,
    handler: Callable[[MCPToolCallRequest], Awaitable[MCPToolCallResult]],
) -> MCPToolCallResult:
    """LangGraph runtime context를 MCP HTTP 헤더로 변환한다."""
    runtime = request.runtime
    context = getattr(runtime, "context", None)
    if context is None:
        raise MCPContextError("MCP 호출에 RequestContext가 필요합니다.")

    user_id = _context_value(context, "user_id")
    env = _context_value(context, "env")
    trace_id = _context_value(context, "trace_id")
    if not all((user_id, env, trace_id)):
        raise MCPContextError("MCP 호출 컨텍스트의 필수 값이 누락되었습니다.")

    headers = {
        "X-User-Id": str(user_id),
        "X-Env": str(env),
        "X-Trace-Id": str(trace_id),
    }
    try:
        return await handler(request.override(headers=headers))
    except MCPContextError:
        raise
    except Exception as exc:
        raise MCPUnavailableError("MCP Tool 호출에 실패했습니다.") from exc


def validate_tool_contract(tools: Sequence[BaseTool]) -> None:
    """명세 v1.2의 12개 Tool이 모두 노출되는지 확인한다."""
    names = {tool.name for tool in tools}
    missing = REQUIRED_TOOL_NAMES - names
    if missing:
        joined = ", ".join(sorted(missing))
        raise MCPToolContractError(f"필수 MCP Tool이 누락되었습니다: {joined}")


def tools_by_feature(tools: Sequence[BaseTool]) -> dict[Feature, list[BaseTool]]:
    """tools/list 결과를 명세의 기능별 허용 목록으로 제한한다."""
    return {
        feature: [tool for tool in tools if tool.name in allowed]
        for feature, allowed in FEATURE_TOOL_NAMES.items()
    }


def tools_for_order_intent(
    tools: Sequence[BaseTool],
    intent_kind: OrderIntentKind | None,
) -> list[BaseTool]:
    """주문 Intent에 필요한 Tool만 반환한다.

    기존 대화나 Intent 추출 전 상태에는 기능 단위 주문 Tool을 그대로 제공한다.
    Intent가 생긴 뒤부터는 승인안 생성 Tool을 CREATE 요청에만 바인딩한다.
    """
    if intent_kind is None:
        allowed = FEATURE_TOOL_NAMES["order"]
    else:
        allowed = ORDER_INTENT_TOOL_NAMES[intent_kind]
    return [tool for tool in tools if tool.name in allowed]


def tools_for_order_draft(tools: Sequence[BaseTool]) -> list[BaseTool]:
    """결정적 주문 생성 단계에서 사용할 create_order_draft Tool만 반환한다."""
    return [tool for tool in tools if tool.name in ORDER_DRAFT_TOOL_NAMES]


def tools_for_stock_identification(tools: Sequence[BaseTool]) -> list[BaseTool]:
    """종목 식별 단계에서 사용할 search_stock Tool만 반환한다."""
    return [tool for tool in tools if tool.name in STOCK_IDENTIFICATION_TOOL_NAMES]


def tools_for_stock_quote(tools: Sequence[BaseTool]) -> list[BaseTool]:
    """종목 시세·기본정보 단계에서 사용할 get_stock_quote Tool만 반환한다."""
    return [tool for tool in tools if tool.name in STOCK_QUOTE_TOOL_NAMES]


def tools_for_stock_trend_opinion(tools: Sequence[BaseTool]) -> list[BaseTool]:
    """기간 추세·투자의견 단계에 필요한 두 Tool만 반환한다."""
    return [tool for tool in tools if tool.name in STOCK_TREND_OPINION_TOOL_NAMES]


def tools_for_stock_analysis_data(tools: Sequence[BaseTool]) -> list[BaseTool]:
    """식별 이후 종목 분석 데이터 조회에 필요한 세 Tool만 반환한다."""
    return [tool for tool in tools if tool.name in STOCK_ANALYSIS_DATA_TOOL_NAMES]


async def load_mcp_tools(settings: Settings | None = None) -> list[BaseTool]:
    """Streamable HTTP MCP 서버에서 LangChain 호환 Tool을 읽는다."""
    settings = settings or get_settings()
    client = MultiServerMCPClient(
        {
            "sadalla": {
                "transport": "streamable_http",
                "url": settings.mcp_server_url,
                "timeout": settings.mcp_timeout_seconds,
                "sse_read_timeout": settings.mcp_timeout_seconds,
            }
        },
        # 순서: 헤더 주입 → 진행 이벤트. 진행 보고자는 worker 가 바인딩할 때만 동작한다.
        tool_interceptors=[inject_context_headers, report_tool_progress],
        handle_tool_errors=True,
    )
    try:
        tools = await client.get_tools(server_name="sadalla")
    except Exception as exc:
        raise MCPUnavailableError("MCP 서버에서 Tool 목록을 불러오지 못했습니다.") from exc

    validate_tool_contract(tools)
    return tools


def make_request_context(user_id: str, env: Env, trace_id: str) -> RequestContext:
    """타입 검증을 마친 AgentRequest 값으로 런타임 컨텍스트를 만든다."""
    return RequestContext(user_id=user_id, env=env, trace_id=trace_id)
