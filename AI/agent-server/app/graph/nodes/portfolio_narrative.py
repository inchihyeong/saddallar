"""구성 신호만 근거로 포트폴리오의 정성 설명을 만든다.

모델에는 라벨만 넘기고 금액·비중·수익률은 넘기지 않는다. 수치는 검증된 원본을
코드가 따로 표시하므로, 모델이 숫자를 지어내거나 다시 계산할 입력 자체가 없다.
"""

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, cast

from pydantic import ValidationError

from app.clients.llm import get_llm
from app.graph.state import GraphState, PortfolioNarrative
from app.prompts.portfolio import PORTFOLIO_NARRATIVE_PROMPT

logger = logging.getLogger(__name__)


class NarrativeModel(Protocol):
    async def ainvoke(self, messages: Any) -> Any: ...


class PortfolioNarrativeError(RuntimeError):
    """정성 설명 생성 또는 검증 실패."""


async def portfolio_narrative_node(
    state: GraphState,
    *,
    model: NarrativeModel | None = None,
) -> dict[str, PortfolioNarrative | None]:
    """검증된 구성 신호를 중립적인 설명 문장으로 바꾼다."""
    signals = state.get("portfolio_signals")
    if signals is None:
        raise PortfolioNarrativeError("정성 설명에는 구성 신호가 필요합니다.")

    resolved_model = model
    if resolved_model is None:
        # 설명 품질이 응답 그대로 노출되므로 보조 모델이 아닌 agent 모델을 쓴다.
        resolved_model = cast(
            NarrativeModel, get_llm().with_structured_output(PortfolioNarrative)
        )

    payload = json.dumps(signals.model_dump(), ensure_ascii=False)
    try:
        narrative = await resolved_model.ainvoke(
            [
                {"role": "system", "content": PORTFOLIO_NARRATIVE_PROMPT},
                {"role": "user", "content": payload},
            ]
        )
        if isinstance(narrative, dict):
            narrative = PortfolioNarrative.model_validate(narrative)
    except ValidationError as exc:
        raise PortfolioNarrativeError("정성 설명이 계약을 벗어났습니다.") from exc
    if not isinstance(narrative, PortfolioNarrative):
        raise PortfolioNarrativeError("정성 설명 형식을 해석하지 못했습니다.")

    logger.info(
        "portfolio narrative generated (comments=%s, caveats=%s)",
        sum(
            comment is not None
            for comment in (
                narrative.concentration_comment,
                narrative.cash_comment,
                narrative.performance_comment,
            )
        ),
        len(narrative.caveats),
    )
    return {"portfolio_narrative": narrative}


def create_portfolio_narrative_node(
    model: NarrativeModel,
) -> Callable[[GraphState], Awaitable[dict[str, PortfolioNarrative | None]]]:
    """테스트와 그래프 조립에서 의존성을 고정한 정성 설명 노드를 만든다."""

    async def node(state: GraphState) -> dict[str, PortfolioNarrative | None]:
        return await portfolio_narrative_node(state, model=model)

    return node
