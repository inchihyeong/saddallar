"""기능별 agent 노드."""

from collections.abc import Sequence

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from app.clients.llm import get_llm
from app.clients.mcp import tools_for_order_intent
from app.config import get_settings
from app.graph.nodes.reply_source import fixed_reply
from app.graph.nodes.scope import UNSUPPORTED_REPLY
from app.graph.state import Feature, GraphState
from app.prompts.system import FEATURE_PROMPTS

ITERATION_LIMIT_REPLY = (
    "도구 호출 횟수 제한에 도달했습니다. 질문을 조금 더 구체적으로 말씀해 주세요."
)
FINANCE_EDUCATION_FAILED_REPLY = "설명을 준비하지 못했습니다. 잠시 후 다시 시도해 주세요."


def create_agent_node(feature: Feature, tools: Sequence[BaseTool]):
    """지정 기능의 Tool만 노출하는 agent 노드를 만든다."""
    prompt = FEATURE_PROMPTS[feature]
    feature_tools = list(tools)

    async def agent_node(state: GraphState) -> dict:
        llm = get_llm()
        model = llm.bind_tools(feature_tools) if feature_tools else llm
        messages = [SystemMessage(content=prompt), *state["messages"]]
        response = await model.ainvoke(messages)

        return {
            "messages": [response],
            "iteration": state.get("iteration", 0) + 1,
            "route": feature,
        }

    agent_node.__name__ = f"{feature}_agent_node"
    return agent_node


def create_order_agent_node(tools: Sequence[BaseTool]):
    """구조화된 주문 Intent에 맞춰 최소 Tool만 바인딩하는 노드를 만든다."""
    order_tools = list(tools)

    async def order_agent_node(state: GraphState) -> dict:
        intent = state.get("order_intent")
        selected_tools = tools_for_order_intent(
            order_tools,
            intent.kind if intent is not None else None,
        )
        llm = get_llm()
        model = llm.bind_tools(selected_tools) if selected_tools else llm
        messages = [SystemMessage(content=FEATURE_PROMPTS["order"]), *state["messages"]]
        response = await model.ainvoke(messages)

        return {
            "messages": [response],
            "iteration": state.get("iteration", 0) + 1,
            "route": "order",
        }

    return order_agent_node


class FinanceEducationReply(BaseModel):
    """금융 개념 설명 결과.

    모델은 "주식과 관련 없는 개념이지만"이라고 말하면서도 설명을 이어가곤 한다.
    그래서 범위 판단을 답변보다 먼저 받고, 거절은 모델 문장이 아니라 코드가 정한다.
    """

    in_scope: bool = Field(description="질문 주제가 주식·증권·투자 개념이면 true")
    answer: str | None = Field(default=None, description="in_scope가 true일 때만 쓰는 설명")


async def finance_education_agent_node(state: GraphState) -> dict:
    """주식 기초 개념만 저비용 모델과 제한된 자연어 대화로 설명한다."""
    settings = get_settings()
    model = get_llm(settings.llm_model_utility).with_structured_output(FinanceEducationReply)
    conversational_messages = [
        message
        for message in state["messages"]
        if isinstance(message, HumanMessage)
        or (isinstance(message, AIMessage) and not message.tool_calls and bool(message.text))
    ]
    messages = [
        SystemMessage(content=FEATURE_PROMPTS["finance_education"]),
        *conversational_messages[-8:],
    ]
    reply = await model.ainvoke(messages)
    if isinstance(reply, dict):
        reply = FinanceEducationReply.model_validate(reply)

    iteration = state.get("iteration", 0) + 1
    if not reply.in_scope:
        # 라우터가 범위 밖 질문을 놓쳐도 여기서 고정 문구로 끝낸다.
        return {
            "messages": [fixed_reply(UNSUPPORTED_REPLY)],
            "iteration": iteration,
            "route": "unsupported",
        }
    answer = (reply.answer or "").strip()
    message = AIMessage(content=answer) if answer else fixed_reply(FINANCE_EDUCATION_FAILED_REPLY)
    return {
        "messages": [message],
        "iteration": iteration,
        "route": "finance_education",
    }


async def iteration_limit_node(state: GraphState) -> dict:
    """비용과 무한 루프를 막고 사용자에게 재질문을 요청한다."""
    return {"messages": [fixed_reply(ITERATION_LIMIT_REPLY)]}


# 이전 단일 노드 import를 사용하는 코드와 테스트를 위한 호환 함수.
agent_node = create_agent_node("general", [])
