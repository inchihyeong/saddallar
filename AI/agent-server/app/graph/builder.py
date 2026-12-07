"""기능별 LangGraph와 MCP Tool ReAct 루프 조립."""

from collections.abc import Callable, Sequence
from functools import partial
from typing import Any

from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode

from app.clients.mcp import (
    tools_by_feature,
    tools_for_order_draft,
    tools_for_stock_analysis_data,
    tools_for_stock_identification,
)
from app.config import get_settings
from app.graph.nodes.agent import (
    create_agent_node,
    create_order_agent_node,
    finance_education_agent_node,
    iteration_limit_node,
)
from app.graph.nodes.final_guardrail import final_guardrail_node
from app.graph.nodes.news_error import guard_news_entry, guard_news_node
from app.graph.nodes.news_filter import news_filter_node
from app.graph.nodes.news_guardrail import (
    news_guardrail_node,
    news_guardrail_reply_node,
    should_block_news,
)
from app.graph.nodes.news_impact import news_impact_node
from app.graph.nodes.news_render import news_render_node
from app.graph.nodes.news_search import news_search_node
from app.graph.nodes.news_summary import news_summary_node
from app.graph.nodes.order_approval import capture_order_approval
from app.graph.nodes.order_confirmation import order_confirmation_node
from app.graph.nodes.order_draft import order_draft_error_node, order_draft_tool_call_node
from app.graph.nodes.order_guardrail import (
    order_guardrail_node,
    order_guardrail_reply_node,
    should_block_order,
)
from app.graph.nodes.order_identification import (
    has_resolved_order_stock,
    order_identification_reply_node,
    order_search_result_node,
    order_search_tool_call_node,
    order_user_symbol_node,
)
from app.graph.nodes.portfolio_error import guard_portfolio_entry, guard_portfolio_narrative
from app.graph.nodes.portfolio_guardrail import (
    portfolio_guardrail_node,
    portfolio_guardrail_reply_node,
    should_block_portfolio,
)
from app.graph.nodes.portfolio_narrative import portfolio_narrative_node
from app.graph.nodes.portfolio_render import (
    portfolio_render_node,
    portfolio_result_guardrail_node,
    should_explain_portfolio,
)
from app.graph.nodes.portfolio_tools import portfolio_tool_call_node
from app.graph.nodes.router import route_node
from app.graph.nodes.scope import general_reply_node, unsupported_reply_node
from app.graph.nodes.stock_analysis_prompt import stock_analysis_prompt_node
from app.graph.nodes.stock_analysis_tools import stock_analysis_tool_call_node
from app.graph.nodes.stock_comparison import (
    duplicate_user_target,
    is_comparison_mode,
    needs_comparison_search,
    needs_peer_candidates,
    peer_targets,
    pending_data_targets,
    stock_comparison_result_guardrail_node,
    stock_comparison_search_result_node,
    stock_comparison_search_tool_call_node,
    stock_comparison_tool_call_node,
    stock_peer_candidates_node,
    unresolved_user_targets,
)
from app.graph.nodes.stock_error import guard_stock_intent, guard_stock_peers, guard_stock_prompt
from app.graph.nodes.stock_guardrail import (
    has_validated_stock_identity,
    stock_result_guardrail_node,
)
from app.graph.nodes.stock_identification import (
    should_search_stock,
    stock_analysis_intent_node,
    stock_search_result_node,
    stock_search_tool_call_node,
)
from app.graph.nodes.stock_render import stock_analysis_render_node
from app.graph.state import Feature, GraphState, RequestContext

# 포트폴리오·뉴스·종목 분석은 정해진 노드 순서로 처리하므로 ReAct 루프에서 제외한다.
_REACT_FEATURES: tuple[Feature, ...] = ("order", "insight")
# 모든 응답 경로는 END 직전에 이 노드를 거친다. 새 종료 경로도 END 대신 여기로 잇는다.
FINAL_GUARDRAIL = "final_guardrail"


def _route_to_agent(state: GraphState) -> str:
    if state["route"] == "general":
        return "general_reply"
    if state["route"] == "finance_education":
        return "finance_education_agent"
    if state["route"] == "unsupported":
        return "unsupported_reply"
    if state["route"] == "order":
        return "order_guardrail"
    if state["route"] == "portfolio":
        return "portfolio_guardrail"
    if state["route"] == "news":
        return "news_guardrail"
    if state["route"] == "stock_analysis":
        return "stock_analysis_intent"
    return f"{state['route']}_agent"


def _after_news_summary(state: GraphState) -> str:
    """영향 분석 요청일 때만 추가 LLM 호출 노드를 거친다."""
    if state.get("news_error") is not None:
        return "news_render"
    intent = state.get("news_intent")
    if intent is not None and intent.kind == "IMPACT_ANALYSIS":
        return "news_impact"
    return "news_render"


def _after_stock_identification(state: GraphState) -> str:
    """종목 식별 상태에 따라 검색, 데이터 조회 또는 안내 응답으로 분기한다."""
    if state.get("stock_analysis_error") is not None:
        return "stock_analysis_render"
    if state.get("stock_analysis_missing_slots"):
        return "stock_analysis_render"
    if should_search_stock(state):
        return "stock_search_tool_call"
    if has_validated_stock_identity(state):
        return "stock_analysis_tool_call"
    return "stock_analysis_render"


def _after_stock_intent(state: GraphState) -> str:
    """한 종목 분석은 기존 식별 흐름으로, 비교·비슷한 종목은 여러 종목 흐름으로 보낸다."""
    if state.get("stock_analysis_error") is not None:
        return "stock_analysis_render"
    if state.get("stock_analysis_missing_slots"):
        return "stock_analysis_render"
    if is_comparison_mode(state):
        return (
            "stock_comparison_search_tool_call"
            if needs_comparison_search(state)
            else "stock_analysis_render"
        )
    return _after_stock_identification(state)


def _after_comparison_search(state: GraphState) -> str:
    """사용자가 말한 종목이 모두 확정됐을 때만 후보 제안이나 조회로 넘어간다."""
    if state.get("stock_analysis_error") is not None:
        return "stock_analysis_render"
    if unresolved_user_targets(state) or duplicate_user_target(state) is not None:
        return "stock_analysis_render"
    if needs_peer_candidates(state):
        return "stock_peer_candidates"
    intent = state.get("stock_analysis_intent")
    if intent is not None and intent.mode == "SIMILAR" and not peer_targets(state):
        # 확정된 후보가 없으면 기준 종목만 조회할 이유가 없다.
        return "stock_analysis_render"
    if pending_data_targets(state):
        return "stock_comparison_tool_call"
    return "stock_analysis_render"


def _after_peer_candidates(state: GraphState) -> str:
    """후보가 있으면 검색하고, 없거나 실패했으면 안내로 끝낸다."""
    if state.get("stock_analysis_error") is None and needs_comparison_search(state):
        return "stock_comparison_search_tool_call"
    return "stock_analysis_render"


def _after_stock_results(state: GraphState) -> str:
    """상세 분석 결과가 있을 때만 정성 설명 모델을 호출한다."""
    if state.get("stock_analysis_error") is not None:
        return "stock_analysis_render"
    intent = state.get("stock_analysis_intent")
    if intent is not None and set(intent.aspects) == {"QUOTE_PRICE"}:
        # 단순 현재가 요청은 검증된 수치만 짧게 표시한다. 정성 분석을 위한 추가
        # LLM 호출은 응답을 길게 만들고 비용·지연만 늘린다.
        return "stock_analysis_render"
    has_result = any(
        result is not None
        for result in (
            state.get("stock_quote_result"),
            state.get("stock_price_history_result"),
            state.get("stock_investment_opinion_result"),
        )
    )
    return "stock_analysis_prompt" if has_result else "stock_analysis_render"


def _after_agent(feature: Feature, max_iterations: int, state: GraphState) -> str:
    last_message = state["messages"][-1]
    has_tool_calls = isinstance(last_message, AIMessage) and bool(last_message.tool_calls)
    if not has_tool_calls:
        return END
    if state.get("iteration", 0) >= max_iterations:
        return "iteration_limit"
    return f"{feature}_tools"


def _after_order_guardrail(state: GraphState) -> str:
    """주문 생성만 결정적 경로로 보내고 조회 요청은 ReAct Agent에 맡긴다."""
    intent = state.get("order_intent")
    if intent is None or intent.kind != "CREATE":
        return "order_agent"
    if intent.stock is not None:
        return "order_search_tool_call"
    if intent.symbol is not None:
        # 사용자가 직접 말한 종목코드는 추측이 아니므로 검색 없이 쓴다.
        return "order_user_symbol"
    # Guardrail이 이미 막는 상태다. Agent로 보내면 LLM이 종목을 추측해 승인안을
    # 만들 수 있으므로 안내로 끝낸다.
    return "order_guardrail_reply"


def _after_order_identification(state: GraphState) -> str:
    """종목이 확정된 주문만 승인안 생성으로 보낸다."""
    return "order_draft_tool_call" if has_resolved_order_stock(state) else (
        "order_identification_reply"
    )


def _after_order_draft(state: GraphState) -> str:
    """승인안이 만들어졌으면 확인 응답으로, 실패했으면 사유 안내로 보낸다."""
    return "order_confirmation" if state.get("approval") is not None else "order_draft_error"


def _after_order_approval(state: GraphState) -> str:
    """승인안 생성 성공 시 결정적 확인 응답으로, 그 외에는 Agent로 보낸다."""
    return "order_confirmation" if state.get("approval") is not None else "order_agent"


def build_graph(
    tools: Sequence[BaseTool] = (),
    checkpointer: Any = None,
    *,
    router: Callable = route_node,
    order_guardrail: Callable = order_guardrail_node,
    portfolio_guardrail: Callable = portfolio_guardrail_node,
    portfolio_narrative: Callable = portfolio_narrative_node,
    news_guardrail: Callable = news_guardrail_node,
    stock_intent: Callable = stock_analysis_intent_node,
    stock_prompt: Callable = stock_analysis_prompt_node,
    stock_peers: Callable = stock_peer_candidates_node,
    max_iterations: int | None = None,
) -> CompiledStateGraph[GraphState, RequestContext, GraphState, GraphState]:
    """MCP Tool을 기능별로 제한하고 그래프를 컴파일한다."""
    max_iterations = max_iterations or get_settings().max_iterations
    grouped_tools = tools_by_feature(tools)
    graph = StateGraph(GraphState, context_schema=RequestContext)

    graph.add_node("router", router)
    graph.add_node(FINAL_GUARDRAIL, final_guardrail_node)
    graph.add_node("general_reply", general_reply_node)
    graph.add_node("finance_education_agent", finance_education_agent_node)
    graph.add_node("unsupported_reply", unsupported_reply_node)
    graph.add_node("iteration_limit", iteration_limit_node)

    graph.add_node("order_agent", create_order_agent_node(grouped_tools["order"]))
    graph.add_node("order_tools", ToolNode(grouped_tools["order"]))
    graph.add_node("order_guardrail", order_guardrail)
    graph.add_node("order_guardrail_reply", order_guardrail_reply_node)
    graph.add_node("order_search_tool_call", order_search_tool_call_node)
    graph.add_node(
        "order_identification_tools",
        ToolNode(tools_for_stock_identification(tools)),
    )
    graph.add_node("order_search_result", order_search_result_node)
    graph.add_node("order_user_symbol", order_user_symbol_node)
    graph.add_node("order_identification_reply", order_identification_reply_node)
    graph.add_node("order_draft_tool_call", order_draft_tool_call_node)
    graph.add_node("order_draft_tools", ToolNode(tools_for_order_draft(tools)))
    graph.add_node("capture_order_draft", capture_order_approval)
    graph.add_node("order_draft_error", order_draft_error_node)

    graph.add_node("portfolio_guardrail", guard_portfolio_entry(portfolio_guardrail))
    graph.add_node("portfolio_guardrail_reply", portfolio_guardrail_reply_node)
    graph.add_node("portfolio_tool_call", portfolio_tool_call_node)
    graph.add_node("portfolio_tools", ToolNode(grouped_tools["portfolio"]))
    graph.add_node("portfolio_result_guardrail", portfolio_result_guardrail_node)
    graph.add_node("portfolio_narrative", guard_portfolio_narrative(portfolio_narrative))
    graph.add_node("portfolio_render", portfolio_render_node)

    graph.add_node("insight_agent", create_agent_node("insight", grouped_tools["insight"]))
    graph.add_node("insight_tools", ToolNode(grouped_tools["insight"]))

    graph.add_node("stock_analysis_intent", guard_stock_intent(stock_intent))
    graph.add_node("stock_search_tool_call", stock_search_tool_call_node)
    graph.add_node(
        "stock_identification_tools",
        ToolNode(tools_for_stock_identification(tools)),
    )
    graph.add_node("stock_search_result", stock_search_result_node)
    graph.add_node("stock_analysis_tool_call", stock_analysis_tool_call_node)
    graph.add_node(
        "stock_analysis_data_tools",
        ToolNode(tools_for_stock_analysis_data(tools)),
    )
    graph.add_node("stock_result_guardrail", stock_result_guardrail_node)
    graph.add_node("stock_analysis_prompt", guard_stock_prompt(stock_prompt))
    graph.add_node("stock_analysis_render", stock_analysis_render_node)

    # 두 종목 비교·비슷한 종목. 비슷한 종목은 검색과 조회 노드를 두 번씩 지난다.
    graph.add_node("stock_comparison_search_tool_call", stock_comparison_search_tool_call_node)
    graph.add_node(
        "stock_comparison_search_tools",
        ToolNode(tools_for_stock_identification(tools)),
    )
    graph.add_node("stock_comparison_search_result", stock_comparison_search_result_node)
    graph.add_node("stock_peer_candidates", guard_stock_peers(stock_peers))
    graph.add_node("stock_comparison_tool_call", stock_comparison_tool_call_node)
    graph.add_node(
        "stock_comparison_data_tools",
        ToolNode(tools_for_stock_analysis_data(tools)),
    )
    graph.add_node(
        "stock_comparison_result_guardrail",
        stock_comparison_result_guardrail_node,
    )

    graph.add_node("news_guardrail", guard_news_entry(news_guardrail))
    graph.add_node("news_guardrail_reply", news_guardrail_reply_node)
    graph.add_node("news_search", guard_news_node(news_search_node))
    graph.add_node("news_filter", guard_news_node(news_filter_node))
    graph.add_node("news_summary", guard_news_node(news_summary_node))
    graph.add_node("news_impact", guard_news_node(news_impact_node))
    graph.add_node("news_render", news_render_node)

    graph.add_node("capture_order_approval", capture_order_approval)
    graph.add_node("order_confirmation", order_confirmation_node)

    graph.add_edge(START, "router")
    graph.add_conditional_edges(
        "router",
        _route_to_agent,
        {
            "general_reply": "general_reply",
            "finance_education_agent": "finance_education_agent",
            "unsupported_reply": "unsupported_reply",
            "order_guardrail": "order_guardrail",
            "stock_analysis_intent": "stock_analysis_intent",
            "insight_agent": "insight_agent",
            "portfolio_guardrail": "portfolio_guardrail",
            "news_guardrail": "news_guardrail",
        },
    )
    graph.add_edge("general_reply", FINAL_GUARDRAIL)
    graph.add_edge("finance_education_agent", FINAL_GUARDRAIL)
    graph.add_edge("unsupported_reply", FINAL_GUARDRAIL)
    graph.add_conditional_edges(
        "order_guardrail",
        lambda state: (
            "order_guardrail_reply"
            if should_block_order(state)
            else _after_order_guardrail(state)
        ),
        {
            "order_guardrail_reply": "order_guardrail_reply",
            "order_search_tool_call": "order_search_tool_call",
            "order_user_symbol": "order_user_symbol",
            "order_agent": "order_agent",
        },
    )
    graph.add_edge("order_guardrail_reply", FINAL_GUARDRAIL)

    graph.add_edge("order_search_tool_call", "order_identification_tools")
    graph.add_edge("order_identification_tools", "order_search_result")
    for identified in ("order_search_result", "order_user_symbol"):
        graph.add_conditional_edges(
            identified,
            _after_order_identification,
            {
                "order_draft_tool_call": "order_draft_tool_call",
                "order_identification_reply": "order_identification_reply",
            },
        )
    graph.add_edge("order_identification_reply", FINAL_GUARDRAIL)
    graph.add_edge("order_draft_tool_call", "order_draft_tools")
    graph.add_edge("order_draft_tools", "capture_order_draft")
    graph.add_conditional_edges(
        "capture_order_draft",
        _after_order_draft,
        {
            "order_confirmation": "order_confirmation",
            "order_draft_error": "order_draft_error",
        },
    )
    graph.add_edge("order_draft_error", FINAL_GUARDRAIL)

    graph.add_conditional_edges(
        "portfolio_guardrail",
        should_block_portfolio,
        {
            True: "portfolio_guardrail_reply",
            False: "portfolio_tool_call",
        },
    )
    graph.add_edge("portfolio_guardrail_reply", FINAL_GUARDRAIL)
    graph.add_edge("portfolio_tool_call", "portfolio_tools")
    graph.add_edge("portfolio_tools", "portfolio_result_guardrail")
    graph.add_conditional_edges(
        "portfolio_result_guardrail",
        should_explain_portfolio,
        {
            True: "portfolio_narrative",
            False: "portfolio_render",
        },
    )
    graph.add_edge("portfolio_narrative", "portfolio_render")
    graph.add_edge("portfolio_render", FINAL_GUARDRAIL)

    graph.add_conditional_edges(
        "news_guardrail",
        should_block_news,
        {
            True: "news_guardrail_reply",
            False: "news_search",
        },
    )
    graph.add_edge("news_guardrail_reply", FINAL_GUARDRAIL)
    graph.add_edge("news_search", "news_filter")
    graph.add_edge("news_filter", "news_summary")
    graph.add_conditional_edges(
        "news_summary",
        _after_news_summary,
        {
            "news_impact": "news_impact",
            "news_render": "news_render",
        },
    )
    graph.add_edge("news_impact", "news_render")
    graph.add_edge("news_render", FINAL_GUARDRAIL)

    graph.add_conditional_edges(
        "stock_analysis_intent",
        _after_stock_intent,
        {
            "stock_search_tool_call": "stock_search_tool_call",
            "stock_analysis_tool_call": "stock_analysis_tool_call",
            "stock_comparison_search_tool_call": "stock_comparison_search_tool_call",
            "stock_analysis_render": "stock_analysis_render",
        },
    )
    graph.add_edge("stock_search_tool_call", "stock_identification_tools")
    graph.add_edge("stock_identification_tools", "stock_search_result")
    graph.add_conditional_edges(
        "stock_search_result",
        _after_stock_identification,
        {
            "stock_analysis_tool_call": "stock_analysis_tool_call",
            "stock_analysis_render": "stock_analysis_render",
        },
    )
    graph.add_edge("stock_analysis_tool_call", "stock_analysis_data_tools")
    graph.add_edge("stock_analysis_data_tools", "stock_result_guardrail")
    graph.add_conditional_edges(
        "stock_result_guardrail",
        _after_stock_results,
        {
            "stock_analysis_prompt": "stock_analysis_prompt",
            "stock_analysis_render": "stock_analysis_render",
        },
    )
    graph.add_edge("stock_analysis_prompt", "stock_analysis_render")
    graph.add_edge("stock_analysis_render", FINAL_GUARDRAIL)

    graph.add_edge("stock_comparison_search_tool_call", "stock_comparison_search_tools")
    graph.add_edge("stock_comparison_search_tools", "stock_comparison_search_result")
    graph.add_conditional_edges(
        "stock_comparison_search_result",
        _after_comparison_search,
        {
            "stock_peer_candidates": "stock_peer_candidates",
            "stock_comparison_tool_call": "stock_comparison_tool_call",
            "stock_analysis_render": "stock_analysis_render",
        },
    )
    graph.add_conditional_edges(
        "stock_peer_candidates",
        _after_peer_candidates,
        {
            "stock_comparison_search_tool_call": "stock_comparison_search_tool_call",
            "stock_analysis_render": "stock_analysis_render",
        },
    )
    graph.add_edge("stock_comparison_tool_call", "stock_comparison_data_tools")
    graph.add_edge("stock_comparison_data_tools", "stock_comparison_result_guardrail")
    graph.add_edge("stock_comparison_result_guardrail", "stock_analysis_render")

    for feature in _REACT_FEATURES:
        agent_name = f"{feature}_agent"
        tool_name = f"{feature}_tools"
        graph.add_conditional_edges(
            agent_name,
            partial(_after_agent, feature, max_iterations),
            {
                tool_name: tool_name,
                "iteration_limit": "iteration_limit",
                END: FINAL_GUARDRAIL,
            },
        )

    graph.add_edge("order_tools", "capture_order_approval")
    graph.add_conditional_edges(
        "capture_order_approval",
        _after_order_approval,
        {
            "order_confirmation": "order_confirmation",
            "order_agent": "order_agent",
        },
    )
    graph.add_edge("order_confirmation", FINAL_GUARDRAIL)
    graph.add_edge("insight_tools", "insight_agent")

    graph.add_edge("iteration_limit", FINAL_GUARDRAIL)
    graph.add_edge(FINAL_GUARDRAIL, END)
    return graph.compile(checkpointer=checkpointer)
