"""orchestrator.run_execution — 스냅샷 → 그래프 입력, stateless 실행, 예외 전파."""

import asyncio
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.schemas import AgentResult
from app.services import orchestrator
from app.worker.events import ContextMessage, ContextSnapshot


def snapshot(*, recent: list[tuple[str, str]] = (), current: str = "지금 질문") -> ContextSnapshot:
    return ContextSnapshot(
        summary=None,
        recent_messages=[
            ContextMessage(message_id=i, role=role, content=content)  # type: ignore[arg-type]
            for i, (role, content) in enumerate(recent, start=1)
        ],
        current_message=ContextMessage(message_id=99, role="USER", content=current),
    )


def test_스냅샷은_시간순_Human_AI_에_현재_발화가_마지막이다() -> None:
    messages = orchestrator.messages_from_snapshot(
        snapshot(recent=[("USER", "삼성전자 얼마야"), ("ASSISTANT", "259,250원입니다.")])
    )

    assert [type(m) for m in messages] == [HumanMessage, AIMessage, HumanMessage]
    assert messages[0].content == "삼성전자 얼마야"
    assert messages[-1].content == "지금 질문"


def test_이전_대화가_없으면_현재_발화_하나다() -> None:
    messages = orchestrator.messages_from_snapshot(snapshot())
    assert len(messages) == 1 and isinstance(messages[0], HumanMessage)


class FakeGraph:
    def __init__(self, result: dict[str, Any] | None = None, delay: float = 0.0):
        self.result = result or {"messages": [AIMessage(content="답")], "approval": None}
        self.delay = delay
        self.calls: list[dict[str, Any]] = []

    async def ainvoke(self, graph_input, config=None, context=None):  # type: ignore[no-untyped-def]
        self.calls.append({"input": graph_input, "config": config, "context": context})
        await asyncio.sleep(self.delay)
        return self.result


async def test_run_execution_은_체크포인터_없는_그래프를_thread_없이_돈다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """💰 stateless. thread_id 를 넘기면 체크포인터를 기대하는 것이고, 재전달 때 다른 워커엔
    기록이 없다."""
    graph = FakeGraph()

    async def fake_get() -> FakeGraph:
        return graph

    monkeypatch.setattr(orchestrator, "get_stateless_graph", fake_get)

    result = await orchestrator.run_execution(
        snapshot(), user_id="42", env="real", trace_id="evt-1", timeout_seconds=5
    )

    assert result.reply == "답"
    call = graph.calls[0]
    assert "thread_id" not in call["config"].get("configurable", {})
    assert call["context"].user_id == "42"
    assert call["context"].env == "real"
    assert call["context"].trace_id == "evt-1"
    assert call["input"]["approval"] is None, "이전 실행의 승인안이 섞이면 안 된다"


async def test_timeout_은_TimeoutError_로_던진다(monkeypatch: pytest.MonkeyPatch) -> None:
    """run() 과 다르게 문구로 바꾸지 않는다. handler 가 AI_JOB_TIMEOUT 으로 매핑해야 한다."""
    graph = FakeGraph(delay=0.2)

    async def fake_get() -> FakeGraph:
        return graph

    monkeypatch.setattr(orchestrator, "get_stateless_graph", fake_get)

    with pytest.raises(TimeoutError):
        await orchestrator.run_execution(
            snapshot(), user_id="42", env="real", trace_id="t", timeout_seconds=0.01
        )


async def test_승인안이_있으면_결과에_실린다(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.schemas import OrderApproval

    approval = OrderApproval.model_validate(
        {
            "approvalId": "ap", "env": "real", "symbol": "005930", "name": "삼성전자",
            "side": "BUY", "qty": 1, "orderType": "MARKET", "estimatedAmount": 259250,
            "isEstimate": True, "worstCaseAmount": 328000, "expiresAt": "2026-09-18T11:33:00+09:00",
        }
    )
    graph = FakeGraph({"messages": [AIMessage(content="승인안")], "approval": approval})

    async def fake_get() -> FakeGraph:
        return graph

    monkeypatch.setattr(orchestrator, "get_stateless_graph", fake_get)
    result: AgentResult = await orchestrator.run_execution(
        snapshot(), user_id="42", env="real", trace_id="t", timeout_seconds=5
    )
    assert result.approval is approval
