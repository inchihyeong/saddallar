"""orchestrator 계약 테스트."""

import asyncio

import pytest
from langchain_core.messages import AIMessage

from app.clients.mcp import MCPUnavailableError
from app.schemas import AgentRequest, OrderApproval
from app.services import orchestrator
from app.services.sessions import SessionBusyError


def make_request(**overrides) -> AgentRequest:
    payload = {
        "message": "삼성전자 얼마야?",
        "user_id": "u1",
        "env": "demo",
        "trace_id": "trace-1",
    }
    payload.update(overrides)
    return AgentRequest(**payload)


async def test_run_returns_reply_and_passes_runtime_context(monkeypatch):
    async def fake_ainvoke(graph_input, config, context):
        assert "user_id" not in graph_input
        assert context.user_id == "u1"
        assert context.env == "demo"
        assert context.trace_id == "trace-1"
        return {"messages": [AIMessage(content="253,500원입니다.")], "approval": None}

    _patch_graph(monkeypatch, fake_ainvoke)
    result = await orchestrator.run(make_request())

    assert result.reply == "253,500원입니다."
    assert result.thread_id
    assert result.approval is None


async def test_run_keeps_given_thread_id(monkeypatch):
    async def fake_ainvoke(graph_input, config, context):
        assert config["configurable"]["thread_id"] == "t-42"
        return {"messages": [AIMessage(content="ok")], "approval": None}

    _patch_graph(monkeypatch, fake_ainvoke)
    result = await orchestrator.run(make_request(thread_id="t-42"))

    assert result.thread_id == "t-42"


async def test_run_returns_order_approval(monkeypatch):
    approval = OrderApproval.model_validate(
        {
            "approvalId": "approval-1",
            "env": "real",
            "symbol": "005930",
            "name": "삼성전자",
            "side": "BUY",
            "qty": 1,
            "orderType": "MARKET",
            "price": None,
            "estimatedAmount": 1000,
            "isEstimate": True,
            "referencePrice": 1000,
            "worstCaseAmount": 1300,
            "expiresAt": "2026-09-07T12:03:00+09:00",
        }
    )

    async def fake_ainvoke(graph_input, config, context):
        return {"messages": [AIMessage(content="승인안을 만들었습니다.")], "approval": approval}

    _patch_graph(monkeypatch, fake_ainvoke)
    result = await orchestrator.run(make_request())

    assert result.approval is not None
    assert result.approval.order_type == "MARKET"
    assert result.approval.worst_case_amount == 1300


async def test_run_returns_message_instead_of_hanging_on_timeout(monkeypatch):
    async def slow_ainvoke(graph_input, config, context):
        await asyncio.sleep(1)
        raise AssertionError("타임아웃으로 중단되어야 한다")

    _patch_graph(monkeypatch, slow_ainvoke)
    monkeypatch.setattr(orchestrator.get_settings(), "agent_timeout_seconds", 0.05)

    result = await orchestrator.run(make_request())
    assert result.reply == orchestrator.TIMEOUT_REPLY


async def test_run_returns_message_when_mcp_is_unavailable(monkeypatch):
    async def fail_to_build_graph():
        raise MCPUnavailableError("offline")

    monkeypatch.setattr(orchestrator, "get_compiled_graph", fail_to_build_graph)
    result = await orchestrator.run(make_request())

    assert result.reply == orchestrator.MCP_UNAVAILABLE_REPLY


async def test_same_thread_concurrent_run_is_rejected(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocking_ainvoke(graph_input, config, context):
        started.set()
        await release.wait()
        return {"messages": [AIMessage(content="완료")], "approval": None}

    _patch_graph(monkeypatch, blocking_ainvoke)
    first = asyncio.create_task(orchestrator.run(make_request(thread_id="busy-thread")))
    await started.wait()

    try:
        with pytest.raises(SessionBusyError):
            await orchestrator.run(make_request(thread_id="busy-thread"))
    finally:
        release.set()
        await first


def _patch_graph(monkeypatch, ainvoke):
    class FakeGraph:
        async def ainvoke(self, graph_input, config, context):
            return await ainvoke(graph_input, config, context)

    async def fake_get_compiled_graph():
        return FakeGraph()

    monkeypatch.setattr(orchestrator, "get_compiled_graph", fake_get_compiled_graph)


@pytest.mark.parametrize("good_env", ["real", "demo"])
def test_env_accepts_kis_notation(good_env):
    assert make_request(env=good_env).env == good_env


# 구 표기 prod/vps 는 mcp-server 가 2026-09-08 에 버렸다. 별칭으로도 받지 않는다.
@pytest.mark.parametrize("bad_env", ["prod", "vps", "dev", "REAL", "Demo", ""])
def test_env_rejects_legacy_and_unknown_notation(bad_env):
    with pytest.raises(ValueError):
        make_request(env=bad_env)
