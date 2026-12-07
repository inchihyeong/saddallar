"""포트폴리오 Intent를 구조화하고 불명확한 요청이 계좌 Tool에 닿지 않게 막는다."""

import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, cast

from langchain_core.messages import AIMessage, HumanMessage

from app.clients.llm import get_llm
from app.config import get_settings
from app.graph.nodes.portfolio_error import PORTFOLIO_ERROR_REPLIES
from app.graph.nodes.reply_source import fixed_reply
from app.graph.state import GraphState, PortfolioIntent
from app.prompts.portfolio import PORTFOLIO_INTENT_PROMPT

logger = logging.getLogger(__name__)

UNKNOWN_PORTFOLIO_REPLY = (
    "원하시는 포트폴리오 정보를 확인하지 못했습니다. "
    "계좌 잔고, 보유 종목 또는 포트폴리오 분석 중 하나를 말씀해 주세요."
)


class IntentModel(Protocol):
    async def ainvoke(self, messages: Any) -> Any: ...


def _conversation_messages(state: GraphState) -> list[HumanMessage | AIMessage]:
    return [
        message
        for message in state["messages"]
        if isinstance(message, HumanMessage)
        or (isinstance(message, AIMessage) and not message.tool_calls and bool(message.text))
    ][-8:]


async def portfolio_guardrail_node(
    state: GraphState,
    *,
    model: IntentModel | None = None,
) -> dict[str, PortfolioIntent | None]:
    """대화에서 포트폴리오 Intent를 추출하고 사용자 원문을 보존한다."""
    messages = _conversation_messages(state)
    latest_user = next(
        (message.text for message in reversed(messages) if isinstance(message, HumanMessage)),
        None,
    )
    if not latest_user:
        raise ValueError("포트폴리오 Guardrail에는 사용자 메시지가 필요합니다.")

    resolved_model = model
    if resolved_model is None:
        settings = get_settings()
        resolved_model = cast(
            IntentModel,
            get_llm(settings.llm_model_utility).with_structured_output(PortfolioIntent),
        )

    intent = await resolved_model.ainvoke(
        [{"role": "system", "content": PORTFOLIO_INTENT_PROMPT}, *messages]
    )
    if isinstance(intent, dict):
        intent = PortfolioIntent.model_validate(intent)
    # 출처 필드는 모델이 요약하거나 바꾸지 못하도록 최신 사용자 원문으로 고정한다.
    intent = intent.model_copy(update={"origin_utterance": latest_user})

    # UNKNOWN은 계좌 Tool을 호출하지 않고 끝나므로 분류 결과를 남겨 두어야
    # 오분류인지 실제로 무관한 요청인지 로그만으로 구분할 수 있다.
    logger.info(
        "portfolio intent classified (kind=%s, stock=%s, symbol=%s)",
        intent.kind,
        intent.stock,
        intent.symbol,
    )
    return {"portfolio_intent": intent}


def should_block_portfolio(state: GraphState) -> bool:
    """불명확한 요청이 계좌 Tool을 호출하지 못하게 한다."""
    if state.get("portfolio_error") is not None:
        return True
    intent = state.get("portfolio_intent")
    return intent is None or intent.kind == "UNKNOWN"


def render_portfolio_guardrail_reply(state: GraphState) -> str:
    """차단 이유를 사용자가 다음 행동을 알 수 있는 문구로 바꾼다."""
    error = state.get("portfolio_error")
    if error is not None:
        return PORTFOLIO_ERROR_REPLIES[error]
    return UNKNOWN_PORTFOLIO_REPLY


async def portfolio_guardrail_reply_node(state: GraphState) -> dict[str, list[AIMessage]]:
    """불명확한 요청을 계좌 Tool 호출 없이 안내로 종료한다."""
    return {"messages": [fixed_reply(render_portfolio_guardrail_reply(state))]}


def create_portfolio_guardrail_node(
    model: IntentModel,
) -> Callable[[GraphState], Awaitable[dict[str, PortfolioIntent | None]]]:
    """테스트와 그래프 조립에서 의존성을 고정한 Guardrail 노드를 만든다."""

    async def node(state: GraphState) -> dict[str, PortfolioIntent | None]:
        return await portfolio_guardrail_node(state, model=model)

    return node
