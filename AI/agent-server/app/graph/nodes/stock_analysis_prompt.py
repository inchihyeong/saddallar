"""검증된 종목 분석 Tool 결과에서 수치 없는 정성 설명을 생성."""

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, cast

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.clients.llm import get_llm
from app.graph.nodes.stock_guardrail import (
    StockIdentityGuardrailError,
    validated_stock_symbol,
)
from app.graph.state import GraphState, StockAnalysisCaveat, StockAnalysisNarrative
from app.prompts.stock_analysis import STOCK_ANALYSIS_NARRATIVE_PROMPT

EMPTY_STOCK_ANALYSIS_OVERVIEW = (
    "검증된 종목 분석 데이터가 없어 정성 분석을 제공할 수 없습니다."
)
EMPTY_STOCK_ANALYSIS_CAVEAT = "조회 오류를 확인한 뒤 다시 요청해 주세요."

_DIGIT_PATTERN = re.compile(r"\d")
_DIRECT_ADVICE_PATTERN = re.compile(
    r"(?:매수|매도|보유|투자)[\s\S]{0,12}"
    r"(?:하세요|하십시오|권합니다|추천합니다)|사세요|파세요"
)


class StockAnalysisPromptError(ValueError):
    """종목 분석 Prompt 입력 또는 구조화 출력 계약 오류."""


class StockAnalysisNarrativeDraft(BaseModel):
    """LLM이 반환해야 하는 수치 없는 종목 분석 설명."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    overview: str = Field(min_length=1, max_length=800)
    quote_comment: str | None = Field(default=None, min_length=1, max_length=500)
    trend_comment: str | None = Field(default=None, min_length=1, max_length=500)
    opinion_comment: str | None = Field(default=None, min_length=1, max_length=500)
    caveats: tuple[StockAnalysisCaveat, ...] = Field(min_length=1, max_length=5)


class StockAnalysisModel(Protocol):
    async def ainvoke(self, messages: Any) -> Any: ...


def _validated_target(state: GraphState) -> tuple[str | None, str | None]:
    try:
        symbol = validated_stock_symbol(state)
    except StockIdentityGuardrailError as exc:
        raise StockAnalysisPromptError(
            "종목 분석 Prompt에는 출처가 확인된 종목이 필요합니다."
        ) from exc

    resolved = state.get("resolved_stock")
    assert resolved is not None
    results = (
        state.get("stock_quote_result"),
        state.get("stock_price_history_result"),
        state.get("stock_investment_opinion_result"),
    )
    if any(result is not None and result.symbol != symbol for result in results):
        raise StockAnalysisPromptError("종목 분석 결과의 종목코드가 분석 대상과 다릅니다.")

    result_name = next(
        (result.name for result in results if result is not None),
        None,
    )
    quote = state.get("stock_quote_result")
    result_market = quote.market if quote is not None else None
    return resolved.name or result_name, resolved.market or result_market


def build_stock_analysis_input(state: GraphState) -> str:
    """LLM에 숫자 원본을 노출하지 않고 검증된 정성 신호만 직렬화한다."""
    intent = state.get("stock_analysis_intent")
    if intent is None:
        raise StockAnalysisPromptError("종목 분석 Prompt에는 분석 Intent가 필요합니다.")
    name, market = _validated_target(state)

    quote = state.get("stock_quote_result")
    history = state.get("stock_price_history_result")
    opinion = state.get("stock_investment_opinion_result")
    opinion_pairs = (
        dict.fromkeys((item.brokerage, item.opinion_label) for item in opinion.opinions)
        if opinion is not None
        else {}
    )
    requested = set(intent.aspects)
    payload = {
        "target": {"name": name, "market": market},
        "evidence": {
            "quote": {
                "requested": bool({"QUOTE_PRICE", "QUOTE_BASIC"}.intersection(requested)),
                "available": quote is not None,
                "sector": quote.sector if quote is not None else None,
                "is_halted": quote.is_halted if quote is not None else None,
                "is_admin_issue": quote.is_admin_issue if quote is not None else None,
            },
            "trend": {
                "requested": "TREND" in requested,
                "available": history is not None,
                "has_data": history.data_points > 0 if history is not None else False,
                "trend": history.trend if history is not None else None,
                "volume_trend": history.volume_trend if history is not None else None,
            },
            "opinion": {
                "requested": "OPINION" in requested,
                "available": opinion is not None,
                "has_opinions": opinion.returned > 0 if opinion is not None else False,
                "opinions": [
                    {"brokerage": brokerage, "opinion_label": opinion_label}
                    for brokerage, opinion_label in opinion_pairs
                ],
            },
        },
        "errors": [
            {"tool": error.tool, "kind": error.kind}
            for error in state.get("stock_tool_errors", ())
        ],
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _validate_draft(value: Any) -> StockAnalysisNarrativeDraft:
    if isinstance(value, StockAnalysisNarrativeDraft):
        return value
    try:
        return StockAnalysisNarrativeDraft.model_validate(value)
    except ValidationError as exc:
        raise StockAnalysisPromptError(
            "종목 분석 구조화 출력 형식이 올바르지 않습니다."
        ) from exc


def _validate_narrative_policy(draft: StockAnalysisNarrativeDraft) -> None:
    texts = (
        draft.overview,
        draft.quote_comment,
        draft.trend_comment,
        draft.opinion_comment,
        *draft.caveats,
    )
    for text in texts:
        if text is None:
            continue
        if _DIGIT_PATTERN.search(text):
            raise StockAnalysisPromptError("종목 분석 설명에는 수치를 포함할 수 없습니다.")
        if _DIRECT_ADVICE_PATTERN.search(text):
            raise StockAnalysisPromptError(
                "종목 분석 설명에는 직접적인 투자 권유를 포함할 수 없습니다."
            )


def _merge_narrative(
    state: GraphState,
    draft: StockAnalysisNarrativeDraft,
) -> StockAnalysisNarrative:
    _validate_narrative_policy(draft)
    section_contract = (
        ("stock_quote_result", "quote_comment"),
        ("stock_price_history_result", "trend_comment"),
        ("stock_investment_opinion_result", "opinion_comment"),
    )
    for result_key, comment_key in section_contract:
        result_available = state.get(result_key) is not None  # type: ignore[literal-required]
        comment = getattr(draft, comment_key)
        if result_available and comment is None:
            raise StockAnalysisPromptError(
                f"{comment_key}는 검증된 Tool 결과가 있으면 필요합니다."
            )
        if not result_available and comment is not None:
            raise StockAnalysisPromptError(
                f"{comment_key}는 검증된 Tool 결과가 없으면 작성할 수 없습니다."
            )
    return StockAnalysisNarrative.model_validate(draft.model_dump())


def _empty_narrative() -> StockAnalysisNarrative:
    return StockAnalysisNarrative(
        overview=EMPTY_STOCK_ANALYSIS_OVERVIEW,
        caveats=(EMPTY_STOCK_ANALYSIS_CAVEAT,),
    )


async def stock_analysis_prompt_node(
    state: GraphState,
    *,
    model: StockAnalysisModel | None = None,
) -> dict[str, StockAnalysisNarrative]:
    """검증된 정성 신호만 전달하고 구조화된 종목 설명을 생성한다."""
    prompt_input = build_stock_analysis_input(state)
    has_result = any(
        state.get(key) is not None
        for key in (
            "stock_quote_result",
            "stock_price_history_result",
            "stock_investment_opinion_result",
        )
    )
    if not has_result:
        return {"stock_analysis_narrative": _empty_narrative()}

    messages = [
        SystemMessage(content=STOCK_ANALYSIS_NARRATIVE_PROMPT),
        HumanMessage(content=prompt_input),
    ]
    try:
        resolved_model = model
        if resolved_model is None:
            resolved_model = cast(
                StockAnalysisModel,
                get_llm().with_structured_output(StockAnalysisNarrativeDraft),
            )
        response = await resolved_model.ainvoke(messages)
    except Exception as exc:
        raise StockAnalysisPromptError("종목 분석 모델 호출에 실패했습니다.") from exc
    narrative = _merge_narrative(state, _validate_draft(response))
    return {"stock_analysis_narrative": narrative}


def create_stock_analysis_prompt_node(
    model: StockAnalysisModel,
) -> Callable[[GraphState], Awaitable[dict[str, StockAnalysisNarrative]]]:
    """테스트와 그래프 조립에서 분석 모델을 고정한 노드를 만든다."""

    async def node(state: GraphState) -> dict[str, StockAnalysisNarrative]:
        return await stock_analysis_prompt_node(state, model=model)

    return node
