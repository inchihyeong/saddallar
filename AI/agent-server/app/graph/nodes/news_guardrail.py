"""뉴스 의도를 구조화하고 검색 조건이 부족한 요청을 사전에 막는다."""

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any, Protocol, cast

from langchain_core.messages import AIMessage, HumanMessage

from app.clients.llm import get_llm
from app.config import get_settings
from app.graph.nodes.news_error import NEWS_ERROR_REPLIES
from app.graph.nodes.news_search import korea_today
from app.graph.nodes.reply_source import fixed_reply
from app.graph.state import GraphState, NewsIntent, NewsSlot
from app.prompts.news import news_intent_prompt

_SLOT_LABELS: dict[NewsSlot, str] = {
    "stock": "종목명 또는 종목코드",
    "keywords": "찾으시는 주제나 키워드",
    "target": "영향을 분석할 종목 또는 주제",
}

UNKNOWN_NEWS_REPLY = (
    "어떤 뉴스를 찾아드릴지 알려주세요. 특정 종목 뉴스, 시장 전반 뉴스, 주제별 뉴스 또는 "
    "뉴스의 영향 분석을 도와드릴 수 있습니다."
)
NEWS_INTENT_REQUIRED_REPLY = (
    "뉴스 요청을 확인하지 못했습니다. 찾으시는 뉴스를 다시 말씀해 주세요."
)


class IntentModel(Protocol):
    async def ainvoke(self, messages: Any) -> Any: ...


def missing_news_slots(intent: NewsIntent) -> tuple[NewsSlot, ...]:
    """검색 노드가 요구하는 조건 중 사용자에게 확인할 값을 반환한다."""
    has_stock = intent.stock is not None or intent.symbol is not None
    if intent.kind == "STOCK_NEWS" and not has_stock:
        return ("stock",)
    if intent.kind == "TOPIC_NEWS" and not intent.keywords:
        return ("keywords",)
    if intent.kind == "IMPACT_ANALYSIS" and not has_stock and not intent.keywords:
        return ("target",)
    return ()


def should_block_news(state: GraphState) -> bool:
    """검색을 실행하기 전에 사용자 응답으로 돌려보내야 하는 상태인지 판정한다."""
    if state.get("news_error") is not None:
        return True
    intent = state.get("news_intent")
    if intent is None or intent.kind == "UNKNOWN":
        return True
    return bool(state.get("news_missing_slots"))


def render_news_guardrail_reply(state: GraphState) -> str:
    """차단 이유를 사용자가 다음 행동을 알 수 있는 문구로 바꾼다."""
    error = state.get("news_error")
    if error is not None:
        return NEWS_ERROR_REPLIES[error]

    intent = state.get("news_intent")
    if intent is None:
        return NEWS_INTENT_REQUIRED_REPLY
    if intent.kind == "UNKNOWN":
        return UNKNOWN_NEWS_REPLY

    missing = state.get("news_missing_slots", ())
    if missing:
        labels = ", ".join(_SLOT_LABELS[slot] for slot in missing)
        return f"뉴스를 찾으려면 다음 정보를 말씀해 주세요: {labels}."
    return NEWS_INTENT_REQUIRED_REPLY


def _conversation_messages(state: GraphState) -> list[HumanMessage | AIMessage]:
    return [
        message
        for message in state["messages"]
        if isinstance(message, HumanMessage)
        or (isinstance(message, AIMessage) and not message.tool_calls and bool(message.text))
    ][-8:]


async def news_guardrail_node(
    state: GraphState,
    *,
    model: IntentModel | None = None,
    current_date_provider: Callable[[], date] = korea_today,
) -> dict:
    """대화에서 뉴스 Intent를 추출하고 검색 필수 조건을 검증한다."""
    messages = _conversation_messages(state)
    latest_user = next(
        (message.text for message in reversed(messages) if isinstance(message, HumanMessage)),
        None,
    )
    if not latest_user:
        raise ValueError("뉴스 Guardrail에는 사용자 메시지가 필요합니다.")

    resolved_model = model
    if resolved_model is None:
        settings = get_settings()
        resolved_model = cast(
            IntentModel,
            get_llm(settings.llm_model_utility).with_structured_output(NewsIntent),
        )

    prompt = news_intent_prompt(current_date_provider())
    intent = await resolved_model.ainvoke(
        [{"role": "system", "content": prompt}, *messages]
    )
    if isinstance(intent, dict):
        intent = NewsIntent.model_validate(intent)
    # 출처 필드는 모델이 요약하거나 바꾸지 못하도록 최신 사용자 원문으로 고정한다.
    intent = intent.model_copy(update={"origin_utterance": latest_user})

    return {
        "news_intent": intent,
        "news_missing_slots": missing_news_slots(intent),
    }


async def news_guardrail_reply_node(state: GraphState) -> dict[str, list[AIMessage]]:
    """차단된 뉴스 요청에 검색을 실행하지 않고 안내한다."""
    return {"messages": [fixed_reply(render_news_guardrail_reply(state))]}


def create_news_guardrail_node(
    model: IntentModel,
    *,
    current_date_provider: Callable[[], date] = korea_today,
) -> Callable[[GraphState], Awaitable[dict]]:
    """테스트와 그래프 조립에서 의존성을 고정한 Guardrail 노드를 만든다."""

    async def node(state: GraphState) -> dict:
        return await news_guardrail_node(
            state,
            model=model,
            current_date_provider=current_date_provider,
        )

    return node
