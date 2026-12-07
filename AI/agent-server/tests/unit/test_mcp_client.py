"""MCP Tool 계약과 요청 헤더 테스트."""

from types import SimpleNamespace
from typing import get_args

import pytest
from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.interceptors import MCPToolCallRequest
from mcp.types import CallToolResult, TextContent

from app.clients.mcp import (
    FEATURE_TOOL_NAMES,
    ORDER_INTENT_TOOL_NAMES,
    PORTFOLIO_INTENT_TOOL_NAME,
    REQUIRED_TOOL_NAMES,
    STOCK_ANALYSIS_DATA_TOOL_NAMES,
    STOCK_IDENTIFICATION_TOOL_NAMES,
    STOCK_QUOTE_TOOL_NAMES,
    STOCK_TREND_OPINION_TOOL_NAMES,
    MCPContextError,
    MCPToolContractError,
    MCPUnavailableError,
    inject_context_headers,
    tools_by_feature,
    tools_for_order_intent,
    tools_for_stock_analysis_data,
    tools_for_stock_identification,
    tools_for_stock_quote,
    tools_for_stock_trend_opinion,
    validate_tool_contract,
)
from app.graph.state import Feature, PortfolioIntentKind, RequestContext


def fake_tool(name: str) -> StructuredTool:
    return StructuredTool.from_function(
        func=lambda: {"ok": True},
        name=name,
        description=f"{name} test tool",
    )


def test_required_tool_contract_and_feature_allowlists():
    tools = [fake_tool(name) for name in sorted(REQUIRED_TOOL_NAMES)]

    validate_tool_contract(tools)
    grouped = tools_by_feature(tools)

    assert len(tools) == 12
    for feature, feature_tools in grouped.items():
        assert {tool.name for tool in feature_tools} == FEATURE_TOOL_NAMES[feature]


def test_every_feature_has_an_explicit_tool_allowlist():
    assert set(FEATURE_TOOL_NAMES) == set(get_args(Feature))
    assert FEATURE_TOOL_NAMES["general"] == frozenset()
    assert FEATURE_TOOL_NAMES["finance_education"] == frozenset()
    assert FEATURE_TOOL_NAMES["unsupported"] == frozenset()


def test_missing_required_tool_fails_fast():
    with pytest.raises(MCPToolContractError, match="search_stock"):
        validate_tool_contract([])


@pytest.mark.parametrize(
    ("intent_kind", "expected_names"),
    [
        ("CREATE", ORDER_INTENT_TOOL_NAMES["CREATE"]),
        ("HISTORY", frozenset({"get_order_history"})),
        ("ORDERABLE", frozenset({"get_orderable_qty", "search_stock"})),
        ("CANCEL", frozenset({"get_order_history"})),
        ("MODIFY", frozenset({"get_order_history"})),
        ("UNKNOWN", ORDER_INTENT_TOOL_NAMES["UNKNOWN"]),
        (None, FEATURE_TOOL_NAMES["order"]),
    ],
)
def test_order_tools_are_limited_by_intent(intent_kind, expected_names):
    tools = [fake_tool(name) for name in sorted(REQUIRED_TOOL_NAMES)]

    selected = tools_for_order_intent(tools, intent_kind)

    assert {tool.name for tool in selected} == expected_names
    if intent_kind is not None:
        # 승인안 Tool은 결정적 주문 경로만 호출한다. Agent에는 어떤 Intent에서도
        # 바인딩하지 않는다.
        assert "create_order_draft" not in {tool.name for tool in selected}


@pytest.mark.parametrize(
    ("intent_kind", "expected_name"),
    [
        ("BALANCE", "get_account_balance"),
        ("HOLDINGS", "get_holdings"),
        ("ANALYSIS", "analyze_portfolio"),
        # UNKNOWN은 계좌 전체를 불필요하게 조회하지 않도록 Tool을 두지 않는다.
        ("UNKNOWN", None),
    ],
)
def test_portfolio_intent_maps_to_single_portfolio_tool(intent_kind, expected_name):
    assert PORTFOLIO_INTENT_TOOL_NAME[intent_kind] == expected_name
    if expected_name is not None:
        assert expected_name in FEATURE_TOOL_NAMES["portfolio"]


def test_every_portfolio_intent_kind_has_tool_mapping():
    assert set(PORTFOLIO_INTENT_TOOL_NAME) == set(get_args(PortfolioIntentKind))


def test_stock_identification_binds_only_search_stock():
    tools = [fake_tool(name) for name in sorted(REQUIRED_TOOL_NAMES)]

    selected = tools_for_stock_identification(tools)

    assert {tool.name for tool in selected} == STOCK_IDENTIFICATION_TOOL_NAMES
    assert STOCK_IDENTIFICATION_TOOL_NAMES == frozenset({"search_stock"})


def test_stock_quote_stage_binds_only_get_stock_quote():
    tools = [fake_tool(name) for name in sorted(REQUIRED_TOOL_NAMES)]

    selected = tools_for_stock_quote(tools)

    assert {tool.name for tool in selected} == STOCK_QUOTE_TOOL_NAMES
    assert STOCK_QUOTE_TOOL_NAMES == frozenset({"get_stock_quote"})


def test_stock_trend_opinion_stage_binds_only_required_tools():
    tools = [fake_tool(name) for name in sorted(REQUIRED_TOOL_NAMES)]

    selected = tools_for_stock_trend_opinion(tools)

    assert {tool.name for tool in selected} == STOCK_TREND_OPINION_TOOL_NAMES
    assert STOCK_TREND_OPINION_TOOL_NAMES == frozenset(
        {"get_price_history", "get_investment_opinion"}
    )


def test_stock_analysis_data_stage_excludes_search_and_other_feature_tools():
    tools = [fake_tool(name) for name in sorted(REQUIRED_TOOL_NAMES)]

    selected = tools_for_stock_analysis_data(tools)
    selected_names = {tool.name for tool in selected}

    assert selected_names == STOCK_ANALYSIS_DATA_TOOL_NAMES
    assert selected_names == {
        "get_stock_quote",
        "get_price_history",
        "get_investment_opinion",
    }
    assert "search_stock" not in selected_names


async def test_runtime_context_is_injected_as_headers():
    captured = None

    async def handler(request):
        nonlocal captured
        captured = request
        return CallToolResult(content=[TextContent(type="text", text="ok")])

    request = MCPToolCallRequest(
        name="get_holdings",
        args={},
        server_name="sadalla",
        runtime=SimpleNamespace(
            context=RequestContext(user_id="u-1", env="demo", trace_id="trace-1")
        ),
    )
    await inject_context_headers(request, handler)

    assert captured.headers == {
        "X-User-Id": "u-1",
        "X-Env": "demo",
        "X-Trace-Id": "trace-1",
    }
    assert captured.args == {}


async def test_missing_runtime_context_is_rejected():
    async def handler(request):
        raise AssertionError("컨텍스트가 없으면 MCP를 호출하면 안 된다")

    request = MCPToolCallRequest(
        name="get_holdings",
        args={},
        server_name="sadalla",
        runtime=None,
    )
    with pytest.raises(MCPContextError):
        await inject_context_headers(request, handler)


async def test_transport_failure_is_normalized():
    async def handler(request):
        raise OSError("offline")

    request = MCPToolCallRequest(
        name="get_holdings",
        args={},
        server_name="sadalla",
        runtime=SimpleNamespace(
            context=RequestContext(user_id="u-1", env="demo", trace_id="trace-1")
        ),
    )
    with pytest.raises(MCPUnavailableError):
        await inject_context_headers(request, handler)
