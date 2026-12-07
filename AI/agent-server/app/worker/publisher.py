"""AiEventPublisher — Kafka 이벤트 6종을 한 곳에서 만든다 (명세 §36).

에이전트·tool 코드가 Kafka 클라이언트를 직접 만지지 않는다. 봉투 조립(eventId·
sequenceNo·occurredAt·key)과 직렬화가 여기 모여 있어야 "어느 이벤트가 규약을 빠뜨렸나"를
따질 일이 없다 — MCP 로깅을 한 파일에 모은 것과 같은 이유다.

💰 **eventId 는 logical event 마다 한 번 만들고, publish 재시도에는 그대로 쓴다** (§11).
Java 가 eventId 로 중복을 걸러내므로, 재시도마다 새 UUID 를 만들면 같은 이벤트가 두 번
반영된다. `_send()` 가 이벤트 객체를 먹고 재시도하는 구조라 이 규칙이 코드로 지켜진다.

전송 계층은 `EventSink` 프로토콜 하나다 — 실제 aiokafka producer 든 테스트용 리스트든.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Protocol

from app.schemas import OrderApproval
from app.worker.context import ExecutionContext
from app.worker.events import (
    AiEvent,
    ApprovalPayload,
    EventType,
    JobCompletedPayload,
    JobFailedPayload,
    JobStartedPayload,
    TerminalCode,
    ToolPayload,
    utc_now_iso,
)

logger = logging.getLogger(__name__)

JOB_STARTED_MESSAGE = "요청을 분석하고 있습니다."

# publish 재시도. terminal 이벤트를 못 보내면 Java 가 Job 을 영원히 PROCESSING 으로 본다.
PUBLISH_ATTEMPTS = 3
PUBLISH_BACKOFF_SECONDS = 0.5


class EventSink(Protocol):
    async def send(self, topic: str, key: bytes, value: bytes) -> None: ...


class PublishError(RuntimeError):
    """재시도를 다 썼는데도 이벤트가 나가지 않았다.

    `event` 를 들고 있다 — 호출자가 **같은 eventId·sequenceNo·바이트로** 나중에 다시 보내려면
    이 객체가 필요하다. 새로 만들면 eventId 가 바뀌어 Java 가 중복으로 저장한다 (§11).
    """

    def __init__(self, message: str, event: AiEvent) -> None:
        super().__init__(message)
        self.event = event


class AiEventPublisher:
    def __init__(self, sink: EventSink, topic: str) -> None:
        self._sink = sink
        self._topic = topic

    # --- Job ---------------------------------------------------------------

    async def job_started(self, ctx: ExecutionContext) -> None:
        await self._emit(
            ctx, "AI_JOB_STARTED", JobStartedPayload(public_message=JOB_STARTED_MESSAGE)
        )

    async def job_completed(
        self, ctx: ExecutionContext, final_answer: str, approval: OrderApproval | None
    ) -> None:
        payload = JobCompletedPayload(
            final_answer=final_answer,
            approval=ApprovalPayload.from_domain(approval) if approval is not None else None,
        )
        await self._emit(ctx, "AI_JOB_COMPLETED", payload)

    async def job_failed(
        self, ctx: ExecutionContext, terminal_code: TerminalCode, public_message: str
    ) -> None:
        await self._emit(
            ctx,
            "AI_JOB_FAILED",
            JobFailedPayload(terminal_code=terminal_code, public_message=public_message),
        )

    # --- Tool --------------------------------------------------------------

    async def tool_started(
        self, ctx: ExecutionContext, tool_call_id: uuid.UUID, tool_code: str, message: str
    ) -> None:
        await self._emit(ctx, "AI_TOOL_STARTED", self._tool(tool_call_id, tool_code, message))

    async def tool_completed(
        self, ctx: ExecutionContext, tool_call_id: uuid.UUID, tool_code: str, message: str
    ) -> None:
        await self._emit(ctx, "AI_TOOL_COMPLETED", self._tool(tool_call_id, tool_code, message))

    async def tool_failed(
        self, ctx: ExecutionContext, tool_call_id: uuid.UUID, tool_code: str, message: str
    ) -> None:
        await self._emit(ctx, "AI_TOOL_FAILED", self._tool(tool_call_id, tool_code, message))

    @staticmethod
    def _tool(tool_call_id: uuid.UUID, tool_code: str, message: str) -> ToolPayload:
        return ToolPayload(tool_call_id=tool_call_id, tool_code=tool_code, public_message=message)

    # --- 재전송 --------------------------------------------------------------

    async def resend(self, event: AiEvent) -> None:
        """이미 만든 이벤트를 그대로 다시 보낸다. 컨슈머가 `PUBLISH_FAILED` 레코드를 재처리할 때.

        새 이벤트를 만들지 않는다 — eventId·executionId·sequenceNo·직렬화 바이트 전부 그대로다.
        deadline 도 보지 않는다. "무엇을 보낼지"는 처음 만들 때 결정됐고 이건 전달만이다.
        """
        await self._send(event)
        logger.info(
            "ai event resent",
            extra={
                "event": "ai_event_resent",
                "eventType": event.event_type,
                "eventId": str(event.event_id),
                "chatId": event.chat_id,
                "aiJobId": event.ai_job_id,
            },
        )

    # --- 내부 ----------------------------------------------------------------

    async def _emit(self, ctx: ExecutionContext, event_type: EventType, payload: Any) -> None:
        event = AiEvent(
            event_id=uuid.uuid4(),  # logical event 당 한 번. 아래 재시도는 이 객체를 재사용한다.
            event_type=event_type,
            occurred_at=utc_now_iso(),
            chat_id=ctx.chat_id,
            ai_job_id=ctx.ai_job_id,
            execution_id=ctx.execution_id,
            sequence_no=ctx.next_sequence(),
            payload=payload.model_dump(by_alias=True, exclude_none=True),
        )
        await self._send(event)
        logger.info(
            "ai event published",
            extra={
                "event": event_type.lower(),
                **ctx.log_fields(),
                "eventId": str(event.event_id),
                "sequenceNo": event.sequence_no,
                # 🔒 payload 는 싣지 않는다. finalAnswer 가 들어 있다.
            },
        )

    async def _send(self, event: AiEvent) -> None:
        key, value = event.kafka_key(), event.kafka_value()
        last: Exception | None = None
        for attempt in range(1, PUBLISH_ATTEMPTS + 1):
            try:
                await self._sink.send(self._topic, key, value)
                return
            except Exception as exc:  # noqa: BLE001 - 어떤 전송 오류든 재시도 대상
                last = exc
                logger.warning(
                    "ai event publish failed",
                    extra={
                        "event": "ai_event_publish_retry",
                        "eventId": str(event.event_id),
                        "attempt": attempt,
                        "cause": type(exc).__name__,
                    },
                )
                if attempt < PUBLISH_ATTEMPTS:
                    await asyncio.sleep(PUBLISH_BACKOFF_SECONDS * attempt)
        raise PublishError(
            f"{event.event_type} 이벤트를 {PUBLISH_ATTEMPTS}회 시도해도 보내지 못했다", event
        ) from last
