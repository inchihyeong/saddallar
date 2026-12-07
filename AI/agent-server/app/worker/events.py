"""Kafka 이벤트 모델 — Java 와 글자 단위로 맞춰야 하는 계약.

기준은 문서(`python_ai_worker_spec_v0.1`)가 아니라 **Java 파서 실제 코드**다
(`BE/.../chat/ai/event/AiChatEventParser.java`). 문서와 다른 데가 있었다:

    문서 AI_JOB_COMPLETED.payload.content     → Java 는 **finalAnswer** 를 읽는다
    문서 AI_JOB_FAILED.payload.failureCode    → Java 는 **terminalCode** 를 읽는다

Java 파서가 거절하는 것 — 하나라도 어긋나면 이벤트가 버려지고 무한 재시도된다:
    producer != "ai-agent"       eventVersion != 1      Kafka key != str(chatId)
    finalAnswer 공백             terminalCode 공백·>64자  publicMessage >500자
    toolCode 공백·>100자         toolCallId UUID 아님    sequenceNo·chatId·aiJobId ≤ 0

`occurredAt` 은 `Instant.parse` 로 읽는다. `Z` 표기로 보낸다 — `+00:00` 도 JDK 12+ 는
받지만 굳이 경계를 시험하지 않는다.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas import OrderApproval

EVENT_VERSION = 1
PRODUCER = "ai-agent"

REQUEST_EVENT_TYPE = "AI_RESPONSE_REQUESTED"

# Java `AiChatEventParser.SUPPORTED_EVENT_TYPES` 와 같다. Java `AiEventTypes` 에는
# AI_JOB_TIMED_OUT·AI_JOB_CANCELLED 도 있지만 파서가 받지 않는다 — 타임아웃은
# AI_JOB_FAILED + terminalCode=AI_JOB_TIMEOUT 으로 보낸다.
EventType = Literal[
    "AI_JOB_STARTED",
    "AI_TOOL_STARTED",
    "AI_TOOL_COMPLETED",
    "AI_TOOL_FAILED",
    "AI_JOB_COMPLETED",
    "AI_JOB_FAILED",
]

# 문서 §24 권장값. Java 는 문자열 길이만 본다(≤64).
TerminalCode = Literal[
    "AI_JOB_TIMEOUT",
    "AI_PROVIDER_UNAVAILABLE",
    "TOOL_REQUIRED_FAILED",
    "INVALID_REQUEST",
    "INTERNAL_AI_ERROR",
]

PublicMessage = Annotated[str, Field(min_length=1, max_length=500)]


def _camel(value: str) -> str:
    first, *rest = value.split("_")
    return first + "".join(part.capitalize() for part in rest)


class KafkaModel(BaseModel):
    """내부 snake_case ↔ 계약 camelCase. 소비 측은 모르는 필드를 버리고(Java 가 필드를
    늘려도 깨지지 않게), 생산 측은 alias 로 직렬화한다."""

    model_config = ConfigDict(alias_generator=_camel, populate_by_name=True, extra="ignore")


def to_instant(value: datetime) -> str:
    """Java `Instant.parse` 가 확실히 읽는 형태 — UTC, 밀리초 3자리, `Z`."""
    utc = value.astimezone(UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def utc_now_iso() -> str:
    return to_instant(datetime.now(UTC))


# --- 소비: AI_RESPONSE_REQUESTED -------------------------------------------


class ContextMessage(KafkaModel):
    message_id: int
    role: Literal["USER", "ASSISTANT"]
    content: str


class ContextSnapshot(KafkaModel):
    """💰 불변 컨텍스트. 재처리·재전달 때도 이 값만 쓴다 — DB 를 다시 읽지 않는다 (명세 §5)."""

    summary: str | None = None
    recent_messages: list[ContextMessage] = Field(default_factory=list)
    current_message: ContextMessage


class RequestPayload(KafkaModel):
    user_id: int = Field(gt=0)
    user_message_id: int = Field(gt=0)
    deadline_at: datetime
    context: ContextSnapshot

    @field_validator("deadline_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("deadlineAt 에는 UTC 오프셋이 필요합니다.")
        return value


class AiRequest(KafkaModel):
    """Java `AiResponseRequestedEvent` 와 1:1."""

    event_id: UUID
    event_type: str
    event_version: int
    occurred_at: datetime
    producer: str
    chat_id: int = Field(gt=0)
    ai_job_id: int = Field(gt=0)
    payload: RequestPayload

    @field_validator("event_type")
    @classmethod
    def must_be_request(cls, value: str) -> str:
        if value != REQUEST_EVENT_TYPE:
            raise ValueError(f"eventType 은 {REQUEST_EVENT_TYPE} 이어야 합니다: {value}")
        return value

    @field_validator("event_version")
    @classmethod
    def must_be_supported(cls, value: int) -> int:
        if value != EVENT_VERSION:
            raise ValueError(f"지원하지 않는 eventVersion: {value}")
        return value


# --- 생산: 6종 이벤트 -----------------------------------------------------


class JobStartedPayload(KafkaModel):
    public_message: PublicMessage


class ToolPayload(KafkaModel):
    tool_call_id: UUID
    tool_code: str = Field(min_length=1, max_length=100)
    public_message: PublicMessage | None = None


class ApprovalPayload(KafkaModel):
    """주문 승인안 — Java `OrderApprovalCommand` 와 필드가 같다 (camelCase).

    `OrderApproval` 은 MCP 응답을 **읽는** 쪽이라 alias 가 입력용이다. 여기서 출력용으로
    다시 감싼다 — 안 그러면 `model_dump(by_alias=True)` 가 snake_case 로 나간다.
    """

    approval_id: str
    env: str
    symbol: str
    name: str
    side: Literal["BUY", "SELL"]
    qty: int
    order_type: Literal["LIMIT", "MARKET"]
    price: int | None = None
    estimated_amount: int
    is_estimate: bool = False
    reference_price: int | None = None
    worst_case_amount: int | None = None
    is_full_sell: bool = False
    profit_loss: int | None = None
    profit_loss_rate: float | None = None
    expires_at: str
    warnings: list[str] = Field(default_factory=list)

    @classmethod
    def from_domain(cls, approval: OrderApproval) -> ApprovalPayload:
        # 구조적 복사. LLM 이 재작성한 값이 아니라 MCP tool 결과 원문이 그대로 간다.
        return cls.model_validate(approval.model_dump())


class JobCompletedPayload(KafkaModel):
    """`finalAnswer` 가 Java 가 읽는 이름이다 (문서의 `content` 아님).

    `approval` 은 Java 파서가 아직 안 읽는 확장 필드다 (2026-09-20). 파서가 payload 를
    JsonNode 로 받아 모르는 필드를 거절하지 않으므로 지금 보내도 안전하고, Java 가
    `AiChatEventProcessor` 에서 꺼내 `AiReplyService` 로 넘기면 주문 승인 카드가 뜬다.
    """

    final_answer: str = Field(min_length=1)
    approval: ApprovalPayload | None = None


class JobFailedPayload(KafkaModel):
    terminal_code: TerminalCode
    public_message: PublicMessage


class AiEvent(KafkaModel):
    """Python → Java 공통 봉투 (문서 §12, Java `AiChatEventEnvelope`)."""

    event_id: UUID
    event_type: EventType
    event_version: int = EVENT_VERSION
    occurred_at: str
    producer: str = PRODUCER
    chat_id: int
    ai_job_id: int
    execution_id: UUID
    sequence_no: int = Field(gt=0)
    payload: dict[str, Any]

    def kafka_key(self) -> bytes:
        """Java 가 `String.valueOf(chatId)` 와 비교한다."""
        return str(self.chat_id).encode()

    def kafka_value(self) -> bytes:
        return self.model_dump_json(by_alias=True, exclude_none=True).encode()
