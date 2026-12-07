"""tool 진행 이벤트 — MCP 인터셉터와 뉴스 검색 wrapper 가 이걸 부른다 (명세 §14·§35).

tool 호출 하나마다 `toolCallId` 를 새로 만들고 STARTED → COMPLETED|FAILED 를 낸다.
MCP tool 12개는 `langchain_mcp_adapters` 의 tool_interceptor 한 곳에서 자동으로 잡히고,
뉴스 검색은 MCP 가 아니라(GMS 웹검색) `news_search` 노드가 직접 `track()` 을 쓴다.

보고자는 **ContextVar** 로 전달한다. 노드는 runtime 컨텍스트를 안 받고 인터셉터는
state 를 안 받아서, 둘 다 닿는 자리가 이것뿐이다. 💰 `graph.ainvoke()` **전에** `bind()`
해야 한다 — asyncio 자식 task 는 생성 시점의 컨텍스트를 복사하므로, 그래프가 돈 뒤에
세팅하면 노드에 보이지 않고 조용히 이벤트가 빠진다. HTTP `/chat` 경로는 bind 하지
않으니 인터셉터가 그냥 통과한다.

💰 **진행 이벤트 실패가 tool 실행을 막으면 안 된다.** Kafka 가 잠깐 죽어도 답변은 나가야
한다. 그래서 여기서는 publish 예외를 잡아 WARNING 만 남긴다 — terminal 이벤트
(COMPLETED/FAILED)만 handler 가 엄격하게 다룬다.

🔒 이벤트에 tool 인자·결과를 싣지 않는다 (§18). 문구는 `tool_codes` 의 고정 템플릿이다.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from typing import Any

from langchain_mcp_adapters.interceptors import MCPToolCallRequest, MCPToolCallResult

from app.worker.context import ExecutionContext
from app.worker.publisher import AiEventPublisher
from app.worker.tool_codes import messages_for

logger = logging.getLogger(__name__)

# 기본값 None. 가변 객체를 기본값으로 두면 모든 요청이 하나를 공유한다.
_current: ContextVar[ToolProgress | None] = ContextVar("tool_progress", default=None)


def current() -> ToolProgress | None:
    return _current.get()


@contextmanager
def bind(progress: ToolProgress):  # type: ignore[no-untyped-def]
    """이 블록 안에서 만들어지는 task 들이 `progress` 를 본다."""
    token = _current.set(progress)
    try:
        yield
    finally:
        _current.reset(token)


class ToolProgress:
    """한 execution 의 tool 진행 보고자."""

    def __init__(self, publisher: AiEventPublisher, ctx: ExecutionContext) -> None:
        self._publisher = publisher
        self._ctx = ctx

    async def started(self, tool_name: str) -> uuid.UUID:
        call_id = uuid.uuid4()
        spec = messages_for(tool_name)
        await self._safe(self._publisher.tool_started(self._ctx, call_id, spec.code, spec.started))
        return call_id

    async def completed(self, tool_name: str, call_id: uuid.UUID) -> None:
        spec = messages_for(tool_name)
        await self._safe(
            self._publisher.tool_completed(self._ctx, call_id, spec.code, spec.completed)
        )

    async def failed(self, tool_name: str, call_id: uuid.UUID) -> None:
        spec = messages_for(tool_name)
        await self._safe(self._publisher.tool_failed(self._ctx, call_id, spec.code, spec.failed))

    @asynccontextmanager
    async def track(self, tool_name: str) -> AsyncIterator[None]:
        """MCP 를 거치지 않는 tool(뉴스 검색)용. 예외가 나면 FAILED 를 내고 다시 던진다."""
        call_id = await self.started(tool_name)
        try:
            yield
        except Exception:
            await self.failed(tool_name, call_id)
            raise
        await self.completed(tool_name, call_id)

    async def _safe(self, coro: Awaitable[None]) -> None:
        try:
            await coro
        except Exception as exc:  # noqa: BLE001 - 진행 이벤트는 답변을 막지 않는다
            logger.warning(
                "tool progress event dropped",
                extra={
                    "event": "ai_tool_progress_dropped",
                    **self._ctx.log_fields(),
                    "cause": type(exc).__name__,
                },
            )


def _is_failure(result: MCPToolCallResult) -> bool:
    """MCP 프로토콜 오류(isError) 또는 우리 봉투의 `ok: false` 둘 다 실패다.

    MCP 서버는 예외를 던지지 않고 항상 `{ok, data}` / `{ok: false, error}` 를 돌려주므로
    (불변조건 2), `MARKET_CLOSED`·`RATE_LIMITED` 같은 도메인 실패는 봉투 안에서만 보인다.
    """
    if getattr(result, "isError", False):
        return True
    structured: Any = getattr(result, "structuredContent", None)
    return isinstance(structured, dict) and structured.get("ok") is False


async def report_tool_progress(
    request: MCPToolCallRequest,
    handler: Callable[[MCPToolCallRequest], Awaitable[MCPToolCallResult]],
) -> MCPToolCallResult:
    """MCP tool 인터셉터. 바인딩된 보고자가 없으면(HTTP /chat 경로) 그냥 통과."""
    progress = current()
    if progress is None:
        return await handler(request)

    call_id = await progress.started(request.name)
    try:
        result = await handler(request)
    except Exception:
        await progress.failed(request.name, call_id)
        raise
    if _is_failure(result):
        await progress.failed(request.name, call_id)
    else:
        await progress.completed(request.name, call_id)
    return result
