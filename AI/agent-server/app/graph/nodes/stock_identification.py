"""종목 분석 Intent 추출과 search_stock 기반 종목 식별."""

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol, cast

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.clients.llm import get_llm
from app.config import get_settings
from app.graph.nodes.stock_comparison import (
    COMPARE_DEFAULT_ASPECTS,
    cleared_comparison_state,
    comparison_targets,
)
from app.graph.nodes.stock_search import (
    build_search_stock_call,
    resolve_search_candidates,
)
from app.graph.state import (
    GraphState,
    ResolvedStock,
    StockAnalysisIntent,
    StockAnalysisSlot,
    StockComparisonTarget,
    StockIdentificationStatus,
    StockSearchCandidate,
)

STOCK_ANALYSIS_INTENT_PROMPT = """사용자의 최신 종목 분석 요청을 구조화하세요.
mode는 요청 형태입니다.
- SINGLE: 한 종목의 시세·기본정보·추세·투자의견 조회
- COMPARE: 두 종목을 비교해 달라는 요청. 첫 번째 종목은 stock·symbol에, 두 번째 종목은
  compare_stock·compare_symbol에 넣으세요. 예: "삼성전자랑 SK하이닉스 비교해줘"
- SIMILAR: 한 종목과 비슷한 종목, 같은 업종 종목, 경쟁사를 알려 달라는 요청. 기준 종목을
  stock·symbol에 넣으세요. 예: "삼성전자랑 비슷한 종목 알려줘", "카카오 경쟁사 어디야?"
세 종목 이상을 한 번에 비교해 달라고 하면 mode는 COMPARE, too_many_targets는 true입니다.
COMPARE가 아니면 compare_stock·compare_symbol은 null, too_many_targets는 false로 두세요.
COMPARE에서 비교할 항목을 특정하지 않았다면 aspects에 QUOTE_BASIC, TREND, OPINION을 넣으세요.
SIMILAR에서는 aspects를 비워 두세요.

aspects는 확인할 분석 항목입니다.
- QUOTE_PRICE: 현재가, 주가, 가격과 전일 대비만 간단히 조회
- QUOTE_BASIC: 시가·고가·저가, 거래량, PER, PBR, 52주 최고·최저, 시가총액 등 상세 조회
- TREND: 1주·1개월·3개월·1년 가격 추세와 변동성 조회
- OPINION: 증권사 투자의견, 목표주가, 컨센서스 조회
한 요청에 여러 항목이 있으면 aspects에 모두 포함하세요.
"현재가 얼마야", "지금 가격 알려줘", "주가가 어떻게 돼"처럼 가격만 물으면
QUOTE_PRICE만 포함하세요. 매수를 고민한다는 표현이 함께 있어도 실제 주문 요청이나
상세 분석 요청이 없고 가격만 물으면 QUOTE_PRICE입니다.
상세 기본정보를 요청하면 QUOTE_BASIC만 포함하고 QUOTE_PRICE를 중복으로 넣지 마세요.
"종목을 분석해줘"처럼 전반적인 분석을 요청하면 QUOTE_BASIC, TREND, OPINION을 포함하세요.
이전 대화가 있어야 이해되는 후속 발화는 대화 맥락을 반영하세요.
사용자가 직접 말한 종목명만 stock·compare_stock에, 직접 말한 6자리 종목코드만
symbol·compare_symbol에 넣으세요.
종목명만 말했다면 코드 자리는 null로 두고 종목코드를 추측하지 마세요.
조회 기간을 명시하지 않았다면 period는 null로 두세요.
요청에서 확인할 수 없는 값은 추측하지 말고 비워 두세요."""



class IntentModel(Protocol):
    async def ainvoke(self, messages: Any) -> Any: ...


class StockAnalysisIntentError(ValueError):
    """종목 분석 Intent 입력 또는 구조화 출력 계약 오류."""


def missing_stock_analysis_slots(
    intent: StockAnalysisIntent,
) -> tuple[StockAnalysisSlot, ...]:
    """종목 분석을 진행하기 전에 사용자에게 확인할 값을 반환한다."""
    missing: list[StockAnalysisSlot] = []
    if intent.stock is None and intent.symbol is None:
        missing.append("target")
    if (
        intent.mode == "COMPARE"
        and not intent.too_many_targets
        and intent.compare_stock is None
        and intent.compare_symbol is None
    ):
        missing.append("compare_target")
    # 비교는 항목이 없으면 기본 항목으로 채우고, 비슷한 종목은 항목과 무관하게 조회한다.
    if intent.mode == "SINGLE" and not intent.aspects:
        missing.append("aspects")
    return tuple(missing)


def normalized_stock_analysis_intent(intent: StockAnalysisIntent) -> StockAnalysisIntent:
    """모드와 맞지 않는 값을 지워 후속 노드가 모드별 필드만 보게 한다."""
    if intent.mode != "COMPARE":
        return intent.model_copy(
            update={
                "compare_stock": None,
                "compare_symbol": None,
                "too_many_targets": False,
                "aspects": () if intent.mode == "SIMILAR" else intent.aspects,
            }
        )
    if not intent.aspects:
        return intent.model_copy(update={"aspects": COMPARE_DEFAULT_ASPECTS})
    return intent


def _conversation_messages(state: GraphState) -> list[HumanMessage | AIMessage]:
    return [
        message
        for message in state["messages"]
        if isinstance(message, HumanMessage)
        or (isinstance(message, AIMessage) and not message.tool_calls and bool(message.text))
    ][-8:]


def _initial_identification(
    intent: StockAnalysisIntent,
) -> tuple[StockIdentificationStatus, ResolvedStock | None]:
    """Intent의 명시적 식별자만으로 최초 종목 식별 상태를 만든다."""
    if intent.stock is not None:
        # 이름과 코드가 함께 있어도 search_stock으로 둘의 일치를 확인한다.
        return "SEARCH_REQUIRED", None
    if intent.symbol is not None:
        return (
            "RESOLVED",
            ResolvedStock(symbol=intent.symbol, source="USER_SYMBOL"),
        )
    return "UNRESOLVED", None


async def stock_analysis_intent_node(
    state: GraphState,
    *,
    model: IntentModel | None = None,
) -> GraphState:
    """대화에서 종목 분석 Intent를 추출하고 최초 식별 상태를 설정한다."""
    messages = _conversation_messages(state)
    latest_user = next(
        (message.text for message in reversed(messages) if isinstance(message, HumanMessage)),
        None,
    )
    if not latest_user:
        raise StockAnalysisIntentError(
            "종목 분석 Intent 추출에는 사용자 메시지가 필요합니다."
        )

    try:
        resolved_model = model
        if resolved_model is None:
            settings = get_settings()
            resolved_model = cast(
                IntentModel,
                get_llm(settings.llm_model_utility).with_structured_output(
                    StockAnalysisIntent
                ),
            )
        intent = await resolved_model.ainvoke(
            [{"role": "system", "content": STOCK_ANALYSIS_INTENT_PROMPT}, *messages]
        )
        if not isinstance(intent, StockAnalysisIntent):
            intent = StockAnalysisIntent.model_validate(intent)
    except Exception as exc:
        raise StockAnalysisIntentError("종목 분석 Intent 추출에 실패했습니다.") from exc
    # 출처 필드는 모델이 요약하거나 바꾸지 못하도록 최신 사용자 원문으로 고정한다.
    intent = normalized_stock_analysis_intent(
        intent.model_copy(update={"origin_utterance": latest_user})
    )
    missing = missing_stock_analysis_slots(intent)
    if intent.mode == "SINGLE":
        status, resolved_stock = _initial_identification(intent)
        targets: tuple[StockComparisonTarget, ...] = ()
    else:
        # 여러 종목은 종목마다 식별 상태를 따로 두므로 한 종목용 식별 키는 쓰지 않는다.
        status, resolved_stock = "UNRESOLVED", None
        targets = () if missing or intent.too_many_targets else comparison_targets(intent)

    # 체크포인터에 남은 이전 종목 후보와 오류가 새 요청에 섞이지 않게 초기화한다.
    return {
        "stock_analysis_intent": intent,
        "stock_analysis_missing_slots": missing,
        "stock_identification_status": status,
        "stock_search_candidates": (),
        "resolved_stock": resolved_stock,
        "stock_identification_error": None,
        "stock_analysis_error": None,
        "stock_quote_result": None,
        "stock_price_history_result": None,
        "stock_investment_opinion_result": None,
        "stock_tool_errors": (),
        "stock_analysis_narrative": None,
        **cleared_comparison_state(targets),
    }


def should_search_stock(state: GraphState) -> bool:
    """현재 상태가 종목명 검색을 필요로 하는지 판정한다."""
    intent = state.get("stock_analysis_intent")
    return (
        intent is not None
        and intent.stock is not None
        and state.get("stock_identification_status") == "SEARCH_REQUIRED"
    )


async def stock_search_tool_call_node(
    state: GraphState,
) -> dict[str, list[AIMessage]]:
    """사용자가 말한 종목명으로 search_stock 호출을 결정적으로 만든다."""
    intent = state.get("stock_analysis_intent")
    if intent is None or intent.stock is None or not should_search_stock(state):
        raise ValueError("종목 검색 Tool 호출에는 검색이 필요한 종목명이 있어야 합니다.")

    tool_call = build_search_stock_call(intent.stock)
    return {"messages": [AIMessage(content="", tool_calls=[tool_call])]}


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


def _result_update(
    status: StockIdentificationStatus,
    *,
    candidates: tuple[StockSearchCandidate, ...] = (),
    resolved_stock: ResolvedStock | None = None,
    error: str | None = None,
) -> GraphState:
    return {
        "stock_identification_status": status,
        "stock_search_candidates": candidates,
        "resolved_stock": resolved_stock,
        "stock_identification_error": error,
    }


def _resolved_from_candidate(candidate: StockSearchCandidate) -> ResolvedStock:
    return ResolvedStock(
        symbol=candidate.symbol,
        name=candidate.name,
        market=candidate.market,
        source="SEARCH_RESULT",
    )


def resolve_stock_search_result(state: GraphState) -> GraphState:
    """search_stock 응답을 검증하고 정확히 일치한 종목만 확정한다."""
    intent = state.get("stock_analysis_intent")
    if intent is None or intent.stock is None:
        raise ValueError("종목 검색 결과 처리에는 종목명이 포함된 Intent가 필요합니다.")

    messages = state.get("messages", [])
    resolution = resolve_search_candidates(
        messages[-1] if messages else None,
        stock=intent.stock,
        symbol=intent.symbol,
    )
    return _result_update(
        resolution.status,
        candidates=resolution.candidates,
        resolved_stock=resolution.resolved,
        error=resolution.error,
    )


async def stock_search_result_node(state: GraphState) -> GraphState:
    """LangGraph 노드 형태로 종목 검색 결과를 식별 상태에 반영한다."""
    return resolve_stock_search_result(state)


def create_stock_analysis_intent_node(
    model: IntentModel,
) -> Callable[[GraphState], Awaitable[GraphState]]:
    """테스트와 그래프 조립에서 Intent 모델 의존성을 고정한다."""

    async def node(state: GraphState) -> GraphState:
        return await stock_analysis_intent_node(state, model=model)

    return node
