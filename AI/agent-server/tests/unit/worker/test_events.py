"""이벤트 모델 — Java 파서가 거절하지 않는 모양인지.

기준은 `BE/.../AiChatEventParser.java` 다. 여기서 깨지는 건 Java 로그에
`AiEventContractException` 으로만 보이고 이벤트가 무한 재시도된다.
"""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.schemas import OrderApproval
from app.worker.events import (
    AiEvent,
    AiRequest,
    ApprovalPayload,
    JobCompletedPayload,
    JobFailedPayload,
    to_instant,
)
from tests.unit.worker.conftest import request_json

INSTANT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


# --- 시간 표기 -------------------------------------------------------------


def test_occurredAt_은_Z_밀리초_3자리다() -> None:
    """Java `Instant.parse`. `+00:00` 도 되지만 경계를 시험하지 않는다."""
    assert INSTANT.match(to_instant(datetime(2026, 9, 18, 1, 30, 0, 123456, tzinfo=UTC)))
    value = to_instant(datetime(2026, 9, 18, 1, 30, 0, 123456, tzinfo=UTC))
    assert value == "2026-09-18T01:30:00.123Z"


def test_KST_입력도_UTC_로_바꿔_쓴다() -> None:
    kst = timezone(timedelta(hours=9))
    assert to_instant(datetime(2026, 9, 18, 10, 30, tzinfo=kst)) == "2026-09-18T01:30:00.000Z"


# --- 봉투 -----------------------------------------------------------------


def test_봉투는_camelCase_이고_producer_는_ai_agent_다() -> None:
    event = AiEvent(
        event_id=uuid.uuid4(),
        event_type="AI_JOB_STARTED",
        occurred_at="2026-09-18T01:30:00.000Z",
        chat_id=100,
        ai_job_id=500,
        execution_id=uuid.uuid4(),
        sequence_no=1,
        payload={"publicMessage": "요청을 분석하고 있습니다."},
    )
    body = json.loads(event.kafka_value())

    assert set(body) == {
        "eventId", "eventType", "eventVersion", "occurredAt", "producer",
        "chatId", "aiJobId", "executionId", "sequenceNo", "payload",
    }
    assert body["producer"] == "ai-agent"
    assert body["eventVersion"] == 1
    uuid.UUID(body["eventId"])
    uuid.UUID(body["executionId"])


def test_Kafka_key_는_chatId_문자열이다() -> None:
    """Java: `String.valueOf(chatId).equals(kafkaKey)` — 아니면 거절."""
    event = AiEvent(
        event_id=uuid.uuid4(), event_type="AI_JOB_STARTED", occurred_at="2026-09-18T01:30:00.000Z",
        chat_id=100, ai_job_id=500, execution_id=uuid.uuid4(), sequence_no=1, payload={},
    )
    assert event.kafka_key() == b"100"


# --- payload 이름: 문서가 아니라 Java -----------------------------------


def test_완료_payload_는_finalAnswer_다() -> None:
    """문서엔 content 라 적혀 있지만 Java 는 finalAnswer 를 읽는다."""
    body = JobCompletedPayload(final_answer="답").model_dump(by_alias=True, exclude_none=True)
    assert body == {"finalAnswer": "답"}


def test_실패_payload_는_terminalCode_다() -> None:
    """문서엔 failureCode 라 적혀 있지만 Java 는 terminalCode 를 읽는다."""
    body = JobFailedPayload(terminal_code="AI_JOB_TIMEOUT", public_message="x").model_dump(
        by_alias=True
    )
    assert body == {"terminalCode": "AI_JOB_TIMEOUT", "publicMessage": "x"}


def test_빈_finalAnswer_는_만들_수_없다() -> None:
    with pytest.raises(ValidationError):
        JobCompletedPayload(final_answer="")


def test_publicMessage_500자_초과는_만들_수_없다() -> None:
    with pytest.raises(ValidationError):
        JobFailedPayload(terminal_code="AI_JOB_TIMEOUT", public_message="x" * 501)


# --- 승인안 -----------------------------------------------------------------


def approval() -> OrderApproval:
    return OrderApproval.model_validate(
        {
            "approvalId": "ap-1", "env": "real", "symbol": "012800", "name": "대창",
            "side": "BUY", "qty": 1, "orderType": "LIMIT", "price": 1187,
            "estimatedAmount": 1187, "isEstimate": False, "referencePrice": 1187,
            "expiresAt": "2026-09-18T11:33:00+09:00", "warnings": ["관리종목입니다"],
        }
    )


def test_승인안은_camelCase_로_나간다() -> None:
    """Java `OrderApprovalCommand` 필드명. OrderApproval 을 그대로 dump 하면 snake_case 다."""
    body = ApprovalPayload.from_domain(approval()).model_dump(by_alias=True, exclude_none=True)

    assert body["approvalId"] == "ap-1"
    assert body["orderType"] == "LIMIT"
    assert body["estimatedAmount"] == 1187
    assert body["expiresAt"] == "2026-09-18T11:33:00+09:00"
    assert "approval_id" not in body and "order_type" not in body


def test_승인안_숫자는_MCP_원문_그대로다() -> None:
    """💰 LLM 이 재작성한 값이 아니라 tool 결과가 간다. 구조적 복사라 값이 바뀔 자리가 없다."""
    src = approval()
    body = ApprovalPayload.from_domain(src).model_dump(by_alias=True)
    assert (body["qty"], body["price"], body["symbol"]) == (src.qty, src.price, src.symbol)


# --- 요청 소비 -------------------------------------------------------------


def test_Java_요청을_읽는다() -> None:
    req = AiRequest.model_validate_json(request_json(chat_id=7, ai_job_id=9, user_id=3))
    assert (req.chat_id, req.ai_job_id, req.payload.user_id) == (7, 9, 3)
    assert req.payload.context.current_message.content == "삼성전자 분석해줘"
    assert req.payload.deadline_at.tzinfo is not None


@pytest.mark.parametrize(
    "bad",
    [
        {"eventType": "AI_JOB_STARTED"},
        {"eventVersion": 2},
        {"chatId": 0},
    ],
)
def test_계약에_안_맞는_요청은_거절한다(bad: dict) -> None:
    with pytest.raises(ValidationError):
        AiRequest.model_validate_json(request_json(**bad))


def test_Java_가_필드를_추가해도_읽힌다() -> None:
    """extra=ignore. 소비 측이 엄격하면 Java 배포마다 우리가 깨진다."""
    req = AiRequest.model_validate_json(request_json(newField="x"))
    assert req.chat_id == 100
