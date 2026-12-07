"""요청 한 건 처리 — 검증 → deadline → 실행 → terminal 이벤트 (명세 §38).

브로커를 모른다. `consumer.py` 가 바이트를 넘기고 결과에 따라 커밋한다. 그래서 Kafka 없이
전부 단위 테스트할 수 있다.

반환값이 곧 커밋 규칙이다 (§26):
    COMPLETED / FAILED      terminal 이벤트가 **나갔다** → 커밋해도 된다
    SKIPPED                 우리 것이 아니거나 못 읽는 메시지 → 커밋 (재전달해도 같은 결과)
    PUBLISH_FAILED          실행은 끝났는데 terminal 이벤트를 못 보냈다 → **커밋하지 않는다**

💰 PUBLISH_FAILED 에서 커밋하지 않는 이유 — 커밋하면 Java 는 그 Job 을 영원히
PROCESSING 으로 본다. 반대로 auto-commit 은 이 보장을 깨므로 쓰지 않는다.

PUBLISH_FAILED 는 **만들어 둔 terminal 이벤트를 함께 돌려준다.** 컨슈머가 그 레코드를
재처리할 때 handler 를 다시 타지 않고 그 이벤트를 그대로 재전송한다 — LLM 을 또 돌리지
않고, eventId·sequenceNo 가 바뀌지 않으며(§11), AI_JOB_STARTED 가 두 번 나가지 않는다.

🔒 실패 문구는 전부 여기 상수다. 예외 메시지·스택·provider 원문은 Java 로 나가지 않는다 (§20).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

import openai
from pydantic import ValidationError

from app.clients.gms_responses import GMSResponsesError
from app.clients.mcp import MCPToolContractError, MCPUnavailableError
from app.config import get_settings
from app.schemas import AgentResult
from app.services import orchestrator
from app.worker import progress as tool_progress
from app.worker.context import ExecutionContext
from app.worker.events import AiEvent, AiRequest, ContextSnapshot, TerminalCode
from app.worker.publisher import AiEventPublisher, PublishError

logger = logging.getLogger(__name__)

# deadline 이 이보다 적게 남았으면 시작하지 않는다. LLM 한 번이 이 안에 끝나지 않는다.
MIN_BUDGET_SECONDS = 3.0

PUBLIC_TIMEOUT = "처리 시간이 초과되어 답변을 만들지 못했습니다. 다시 시도해 주세요."
PUBLIC_TOOL_FAILED = (
    "주식 조회 도구에 연결할 수 없어 답변을 만들지 못했습니다. 잠시 후 다시 시도해 주세요."
)
PUBLIC_PROVIDER_FAILED = "답변 생성에 실패했습니다. 잠시 후 다시 시도해 주세요."
PUBLIC_INTERNAL = "일시적인 오류로 답변을 만들지 못했습니다. 다시 시도해 주세요."


class Outcome(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    PUBLISH_FAILED = "publish_failed"


@dataclass(frozen=True)
class HandleResult:
    outcome: Outcome
    # PUBLISH_FAILED 일 때만 있다. 컨슈머가 이걸 들고 재전송한다.
    terminal_event: AiEvent | None = None

    @property
    def commit(self) -> bool:
        return self.outcome is not Outcome.PUBLISH_FAILED


Runner = Callable[..., Awaitable[AgentResult]]
Clock = Callable[[], datetime]


def _decode(raw: bytes | str) -> AiRequest:
    return AiRequest.model_validate_json(raw)


async def handle(
    raw: bytes | str,
    publisher: AiEventPublisher,
    *,
    runner: Runner | None = None,
    clock: Clock | None = None,
) -> HandleResult:
    """Kafka 레코드 하나를 끝까지 처리한다. 예외를 밖으로 던지지 않는다."""
    run = runner or orchestrator.run_execution
    now = clock or (lambda: datetime.now(UTC))
    settings = get_settings()

    # --- 검증 (§6) — 우리가 처리할 수 없는 메시지는 이벤트 없이 넘긴다 -------------
    # aiJobId 를 모르는데 AI_JOB_FAILED 를 낼 수 없다. 로그만 남기고 커밋한다.
    try:
        request = _decode(raw)
    except ValidationError as exc:
        logger.warning(
            "ai request rejected",
            extra={"event": "ai_request_invalid", "errors": exc.error_count()},
        )
        return HandleResult(Outcome.SKIPPED)

    ctx = ExecutionContext.from_request(request)
    log = {**ctx.log_fields(), "requestEventId": str(request.event_id)}

    # --- deadline (§7.1) — 이미 지났으면 LLM 비용을 쓰지 않는다 --------------------
    remaining = ctx.remaining_seconds(now())
    if remaining < MIN_BUDGET_SECONDS:
        logger.warning(
            "ai request expired before start",
            extra={"event": "ai_job_expired", **log, "remainingSeconds": round(remaining, 1)},
        )
        return await _fail(publisher, ctx, "AI_JOB_TIMEOUT", PUBLIC_TIMEOUT)

    # --- 실행 ----------------------------------------------------------------------
    # AI_JOB_STARTED 가 실패해도(§26 은 terminal 만 요구) 실행은 한다. 진행 이벤트다.
    try:
        await publisher.job_started(ctx)
    except PublishError:
        logger.warning(
            "job started event dropped", extra={"event": "ai_job_started_dropped", **log}
        )

    logger.info("ai job started", extra={"event": "ai_job_started", **log})
    if request.payload.context.summary:
        # Java 는 아직 summary 를 null 로 보낸다(AiContextSnapshotFactory). 우리도 그래프에
        # 넣지 않는다 — 노드가 요약을 받는 자리가 없다. Java 가 채우기 시작하는 순간 이
        # 로그로 알아채고 노드 쪽 작업을 시작한다. 🔒 요약 본문은 싣지 않는다.
        logger.warning(
            "conversation summary received but not used",
            extra={
                "event": "ai_context_summary_ignored",
                **log,
                "summaryChars": len(request.payload.context.summary),
            },
        )
    started = now()
    progress = tool_progress.ToolProgress(publisher, ctx)

    try:
        with tool_progress.bind(progress):
            result = await run(
                _snapshot(request),
                user_id=str(ctx.user_id),
                env=settings.worker_env,
                trace_id=ctx.trace_id(),
                timeout_seconds=remaining,
            )
    except TimeoutError:
        return await _fail(publisher, ctx, "AI_JOB_TIMEOUT", PUBLIC_TIMEOUT, log=log)
    except (MCPUnavailableError, MCPToolContractError):
        return await _fail(publisher, ctx, "TOOL_REQUIRED_FAILED", PUBLIC_TOOL_FAILED, log=log)
    except (openai.APIError, GMSResponsesError):
        return await _fail(
            publisher, ctx, "AI_PROVIDER_UNAVAILABLE", PUBLIC_PROVIDER_FAILED, log=log
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("ai job crashed", extra={"event": "ai_job_crashed", **log})
        return await _fail(publisher, ctx, "INTERNAL_AI_ERROR", PUBLIC_INTERNAL, log=log)

    # 실행은 끝났는데 그 사이 deadline 이 지났으면 Java 가 결과를 버린다 (§38).
    # 성공을 보내지 않는다.
    if ctx.remaining_seconds(now()) <= 0:
        return await _fail(publisher, ctx, "AI_JOB_TIMEOUT", PUBLIC_TIMEOUT, log=log)

    if not result.reply.strip():
        # Java 파서가 빈 finalAnswer 를 거절한다. 보내면 무한 재시도에 걸린다.
        logger.error("empty final answer", extra={"event": "ai_job_empty_answer", **log})
        return await _fail(publisher, ctx, "INTERNAL_AI_ERROR", PUBLIC_INTERNAL, log=log)

    try:
        await publisher.job_completed(ctx, result.reply, result.approval)
    except PublishError as exc:
        logger.error(
            "terminal event publish failed", extra={"event": "ai_job_publish_failed", **log}
        )
        return HandleResult(Outcome.PUBLISH_FAILED, exc.event)

    logger.info(
        "ai job completed",
        extra={
            "event": "ai_job_completed",
            **log,
            "durationMs": round((now() - started).total_seconds() * 1000, 1),
            "hasApproval": result.approval is not None,
            # 🔒 reply 는 싣지 않는다.
        },
    )
    return HandleResult(Outcome.COMPLETED)


async def _fail(
    publisher: AiEventPublisher,
    ctx: ExecutionContext,
    code: TerminalCode,
    message: str,
    *,
    log: dict[str, Any] | None = None,
) -> HandleResult:
    try:
        await publisher.job_failed(ctx, code, message)
    except PublishError as exc:
        logger.error(
            "terminal event publish failed",
            extra={"event": "ai_job_publish_failed", **(log or ctx.log_fields())},
        )
        return HandleResult(Outcome.PUBLISH_FAILED, exc.event)
    logger.warning(
        "ai job failed",
        extra={"event": "ai_job_failed", **(log or ctx.log_fields()), "terminalCode": code},
    )
    return HandleResult(Outcome.FAILED)


def _snapshot(request: AiRequest) -> ContextSnapshot:
    return request.payload.context
