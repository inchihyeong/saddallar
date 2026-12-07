"""그래프 실행 진입점.

전송 계층(HTTP·MQ)과 무관하다. 어떤 진입점이든 AgentRequest를 만들어
run()에 넘기고 AgentResult를 받는다.

그래프와 체크포인터는 프로세스당 한 번만 만들어 재사용한다.
"""

import asyncio
import logging
import uuid

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph

from app.clients.mcp import (
    MCPToolContractError,
    MCPUnavailableError,
    load_mcp_tools,
    make_request_context,
)
from app.config import get_settings
from app.graph.builder import build_graph
from app.graph.state import GraphState, RequestContext
from app.schemas import AgentRequest, AgentResult, Env
from app.services.sessions import get_session_manager
from app.worker.events import ContextSnapshot

logger = logging.getLogger(__name__)

# 타임아웃 예산(Java 20s > agent 15s > MCP 8s > KIS 2.5s)을 넘겼을 때
# 사용자에게 보여줄 문구.
TIMEOUT_REPLY = "요청 처리가 지연되어 중단했습니다. 잠시 후 다시 시도해 주세요."
MCP_UNAVAILABLE_REPLY = "주식 조회 도구에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요."

_compiled_graph: CompiledStateGraph[GraphState, RequestContext, GraphState, GraphState] | None = (
    None
)
# 워커용. 체크포인터 없이 컴파일한다 — 아래 run_execution 참조.
_stateless_graph: CompiledStateGraph[GraphState, RequestContext, GraphState, GraphState] | None = (
    None
)
_graph_lock = asyncio.Lock()
_session_manager = get_session_manager()
_checkpointer = _session_manager.checkpointer


async def get_compiled_graph() -> CompiledStateGraph[
    GraphState, RequestContext, GraphState, GraphState
]:
    """MCP tools/list 결과로 그래프를 한 번만 조립한다."""
    global _compiled_graph
    if _compiled_graph is not None:
        return _compiled_graph

    async with _graph_lock:
        if _compiled_graph is None:
            tools = await load_mcp_tools()
            _compiled_graph = build_graph(tools, checkpointer=_checkpointer)
    return _compiled_graph


async def get_stateless_graph() -> CompiledStateGraph[
    GraphState, RequestContext, GraphState, GraphState
]:
    """체크포인터 없는 그래프. Kafka 워커가 쓴다.

    💰 워커는 stateless 여야 한다 (명세 §5). 대화 맥락은 Java 가 요청에 실어 보낸 스냅샷에서
    매번 다시 조립하고, 같은 요청이 다른 워커에 재전달돼도 같은 입력이어야 한다.
    InMemorySaver 를 쓰면 ① 다른 파드에는 기록이 없고 ② 한 파드 안에서는 실행마다 새
    thread 가 쌓여 메모리가 새며 ③ 이전 실행의 승인안이 다음 답에 섞일 수 있다.
    """
    global _stateless_graph
    if _stateless_graph is not None:
        return _stateless_graph

    async with _graph_lock:
        if _stateless_graph is None:
            tools = await load_mcp_tools()
            _stateless_graph = build_graph(tools, checkpointer=None)
    return _stateless_graph


def messages_from_snapshot(snapshot: ContextSnapshot) -> list[AnyMessage]:
    """Java 스냅샷 → 그래프 입력. recentMessages 는 시간순이고 currentMessage 가 마지막이다.

    `summary` 는 아직 쓰지 않는다. 노드들이 state.messages 에서 Human/AI 만 골라 자기
    시스템 프롬프트 뒤에 붙이는 구조라, 요약을 HumanMessage 로 끼우면 사용자 발화로
    오인돼 라우터가 잘못 분류할 수 있다. 노드가 요약을 받는 자리를 만든 뒤에 붙인다.
    """
    messages: list[AnyMessage] = []
    for item in snapshot.recent_messages:
        if item.role == "USER":
            messages.append(HumanMessage(content=item.content))
        else:
            messages.append(AIMessage(content=item.content))
    messages.append(HumanMessage(content=snapshot.current_message.content))
    return messages


async def run_execution(
    snapshot: ContextSnapshot,
    *,
    user_id: str,
    env: Env,
    trace_id: str,
    timeout_seconds: float,
) -> AgentResult:
    """Kafka 워커 진입점. `run()` 과 달리 예외를 **밖으로 던진다.**

    HTTP `/chat` 은 어떤 실패든 사용자 문구로 바꿔 200 을 주지만, 워커는 실패 종류에 따라
    Java 에 다른 terminalCode 를 보내야 한다 (AI_JOB_TIMEOUT / TOOL_REQUIRED_FAILED /
    AI_PROVIDER_UNAVAILABLE). 그 분류는 handler 가 한다.

    timeout 은 호출자가 deadline 잔여로 계산해 준다. 여기서 별도 상한을 두지 않는다.
    """
    settings = get_settings()
    graph_input: GraphState = {
        "messages": messages_from_snapshot(snapshot),
        "iteration": 0,
        "approval": None,
    }
    context = make_request_context(user_id, env, trace_id)
    config: RunnableConfig = {"recursion_limit": settings.recursion_limit}

    async with asyncio.timeout(timeout_seconds):
        graph = await get_stateless_graph()
        result = await graph.ainvoke(graph_input, config=config, context=context)

    return AgentResult(
        reply=result["messages"][-1].text,
        thread_id=trace_id,  # 워커에는 thread 개념이 없다. 추적용으로 traceId 를 넣는다.
        approval=result.get("approval"),
    )


async def run(request: AgentRequest) -> AgentResult:
    """사용자 메시지를 그래프에 흘리고 결과를 돌려준다.

    상위(Java)가 20s에서 끊으므로 그 안쪽인 15s에서 먼저 정리한다.
    """
    settings = get_settings()
    thread_id = request.thread_id or str(uuid.uuid4())

    graph_input: GraphState = {
        "messages": [HumanMessage(content=request.message)],
        "iteration": 0,
        # 체크포인터에 남은 이전 턴의 승인안을 이번 응답에 재사용하지 않는다.
        "approval": None,
    }
    context = make_request_context(request.user_id, request.env, request.trace_id)
    config: RunnableConfig = {
        "configurable": {"thread_id": thread_id},
        # 루프 폭주 시 크레딧을 지키기 위한 상한.
        "recursion_limit": settings.recursion_limit,
    }

    try:
        async with _session_manager.exclusive(thread_id):
            async with asyncio.timeout(settings.agent_timeout_seconds):
                graph = await get_compiled_graph()
                result = await graph.ainvoke(graph_input, config=config, context=context)
    except TimeoutError:
        logger.warning(
            "agent timeout after %ss (trace_id=%s, thread_id=%s)",
            settings.agent_timeout_seconds,
            request.trace_id,
            thread_id,
        )
        return AgentResult(reply=TIMEOUT_REPLY, thread_id=thread_id)
    except (MCPUnavailableError, MCPToolContractError):
        logger.exception("MCP integration failed (trace_id=%s)", request.trace_id)
        return AgentResult(reply=MCP_UNAVAILABLE_REPLY, thread_id=thread_id)

    return AgentResult(
        reply=result["messages"][-1].text,
        thread_id=thread_id,
        approval=result.get("approval"),
    )
