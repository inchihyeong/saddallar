"""한 Job 실행 동안 들고 다니는 컨텍스트 (명세 §37).

`aiJobId` 는 Java 가 만든 업무 식별자고, `executionId` 는 **이 워커가 실제로 한 번
실행한 것**의 식별자다. 같은 요청이 Kafka 재전달로 다시 오면 aiJobId 는 같고
executionId 는 새로 만든다 (§9). Java 는 executionId 가 달라도 terminal 전이는 한 번만
받아 주므로(§27) 중복 실행 자체는 허용된다.
"""

from __future__ import annotations

import itertools
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.worker.events import AiRequest


@dataclass
class ExecutionContext:
    chat_id: int
    ai_job_id: int
    user_id: int
    user_message_id: int
    request_event_id: uuid.UUID
    deadline_at: datetime
    execution_id: uuid.UUID = field(default_factory=uuid.uuid4)
    _sequence: itertools.count[int] = field(default_factory=lambda: itertools.count(1), repr=False)

    @classmethod
    def from_request(cls, request: AiRequest) -> ExecutionContext:
        return cls(
            chat_id=request.chat_id,
            ai_job_id=request.ai_job_id,
            user_id=request.payload.user_id,
            user_message_id=request.payload.user_message_id,
            request_event_id=request.event_id,
            deadline_at=request.payload.deadline_at,
        )

    def next_sequence(self) -> int:
        """execution 안에서 1부터 단조 증가 (§10). correctness 식별자가 아니라 표시용이다."""
        return next(self._sequence)

    def remaining_seconds(self, now: datetime | None = None) -> float:
        """💰 deadline 은 Java 가 정한 것이고 재시도해도 늘리지 않는다 (§7.2).

        음수면 이미 지난 것이다. 호출자가 0 이하를 보고 즉시 AI_JOB_TIMEOUT 을 낸다.
        """
        current = now or datetime.now(UTC)
        return (self.deadline_at - current).total_seconds()

    def trace_id(self) -> str:
        """MCP `X-Trace-Id`. 요청 eventId 를 그대로 써서 Java 로그와 한 키로 묶인다."""
        return str(self.request_event_id)

    def log_fields(self) -> dict[str, object]:
        """명세 §33 권장 상관 필드. 값에 발화·답변·tool 결과는 넣지 않는다."""
        return {
            "chatId": self.chat_id,
            "aiJobId": self.ai_job_id,
            "executionId": str(self.execution_id),
        }
