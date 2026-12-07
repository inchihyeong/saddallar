"""tool 진행 이벤트 — 인터셉터·ContextVar·실패 판정."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from langchain_mcp_adapters.interceptors import MCPToolCallRequest
from mcp.types import CallToolResult, TextContent

from app.worker import progress
from app.worker.context import ExecutionContext
from app.worker.publisher import AiEventPublisher
from tests.unit.worker.conftest import FakeSink


def ctx() -> ExecutionContext:
    return ExecutionContext(
        chat_id=100, ai_job_id=500, user_id=42, user_message_id=1000,
        request_event_id=uuid.uuid4(),
        deadline_at=datetime.now(UTC) + timedelta(minutes=5),
    )


def mcp_request(name: str = "get_stock_quote") -> MCPToolCallRequest:
    return MCPToolCallRequest(name=name, args={"symbol": "005930"}, server_name="sadalla")


def ok_result(structured: dict) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text="{}")], structuredContent=structured, isError=False
    )


async def test_바인딩_없으면_인터셉터는_그냥_통과한다(sink: FakeSink) -> None:
    """HTTP /chat 경로. 이벤트를 낼 곳이 없다."""
    result = await progress.report_tool_progress(
        mcp_request(), lambda r: _ret(ok_result({"ok": True}))
    )
    assert result.structuredContent == {"ok": True}
    assert sink.sent == []


async def test_성공한_tool_은_STARTED_COMPLETED(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    with progress.bind(progress.ToolProgress(publisher, ctx())):
        await progress.report_tool_progress(
            mcp_request(), lambda r: _ret(ok_result({"ok": True}))
        )

    assert sink.types() == ["AI_TOOL_STARTED", "AI_TOOL_COMPLETED"]
    started, completed = sink.sent
    assert started.body["payload"]["toolCode"] == "STOCK_PRICE_LOOKUP"
    assert started.body["payload"]["toolCallId"] == completed.body["payload"]["toolCallId"]
    uuid.UUID(started.body["payload"]["toolCallId"])


async def test_봉투_ok_false_는_FAILED_다(publisher: AiEventPublisher, sink: FakeSink) -> None:
    """MCP 는 예외를 안 던지고 {ok:false} 로 준다. MARKET_CLOSED 도 사용자에겐 실패다."""
    failed = ok_result({"ok": False, "error": {"code": "MARKET_CLOSED"}})
    with progress.bind(progress.ToolProgress(publisher, ctx())):
        await progress.report_tool_progress(mcp_request(), lambda r: _ret(failed))

    assert sink.types() == ["AI_TOOL_STARTED", "AI_TOOL_FAILED"]


async def test_예외가_나면_FAILED_를_내고_다시_던진다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    async def boom(_: MCPToolCallRequest) -> CallToolResult:
        raise ConnectionError("mcp down")

    with progress.bind(progress.ToolProgress(publisher, ctx())):
        with pytest.raises(ConnectionError):
            await progress.report_tool_progress(mcp_request(), boom)

    assert sink.types() == ["AI_TOOL_STARTED", "AI_TOOL_FAILED"]


async def test_tool_호출마다_toolCallId_가_다르다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """명세 §15. 같은 tool 을 두 번 불러도 각각 다른 id."""
    with progress.bind(progress.ToolProgress(publisher, ctx())):
        for _ in range(2):
            await progress.report_tool_progress(
                mcp_request(), lambda r: _ret(ok_result({"ok": True}))
            )

    ids = {s.body["payload"]["toolCallId"] for s in sink.sent}
    assert len(ids) == 2


async def test_진행_이벤트_실패는_tool_실행을_막지_않는다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """💰 Kafka 가 죽어도 답변은 나가야 한다. 진행 이벤트는 WARNING 으로 삼킨다."""
    sink.fail_types = {"AI_TOOL_STARTED", "AI_TOOL_COMPLETED"}
    with progress.bind(progress.ToolProgress(publisher, ctx())):
        result = await progress.report_tool_progress(
            mcp_request(), lambda r: _ret(ok_result({"ok": True}))
        )
    assert result.structuredContent == {"ok": True}


async def test_이벤트에_tool_인자와_결과가_없다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """🔒 명세 §18·§20. 종목·잔고가 프론트 진행 표시로 새면 안 된다."""
    with progress.bind(progress.ToolProgress(publisher, ctx())):
        await progress.report_tool_progress(
            mcp_request(), lambda r: _ret(ok_result({"ok": True, "data": {"cash": 25822}}))
        )
    for sent in sink.sent:
        raw = sent.value.decode()
        assert "005930" not in raw and "25822" not in raw


async def test_track_은_MCP_아닌_tool_용이다(publisher: AiEventPublisher, sink: FakeSink) -> None:
    with progress.bind(progress.ToolProgress(publisher, ctx())):
        async with progress.current().track("news_search"):  # type: ignore[union-attr]
            pass
    assert sink.types() == ["AI_TOOL_STARTED", "AI_TOOL_COMPLETED"]
    assert sink.sent[0].body["payload"]["toolCode"] == "NEWS_SEARCH"


async def test_모르는_tool_이름도_이벤트는_낸다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    with progress.bind(progress.ToolProgress(publisher, ctx())):
        await progress.report_tool_progress(
            mcp_request("brand_new_tool"), lambda r: _ret(ok_result({"ok": True}))
        )
    assert sink.sent[0].body["payload"]["toolCode"] == "UNKNOWN_TOOL"


async def _ret(value: CallToolResult) -> CallToolResult:
    return value
