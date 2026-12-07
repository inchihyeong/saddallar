"""AiEventPublisher — eventId 유지·sequenceNo·재시도."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.worker.context import ExecutionContext
from app.worker.publisher import PUBLISH_ATTEMPTS, AiEventPublisher, PublishError
from tests.unit.worker.conftest import FakeSink


def ctx() -> ExecutionContext:
    return ExecutionContext(
        chat_id=100, ai_job_id=500, user_id=42, user_message_id=1000,
        request_event_id=uuid.uuid4(),
        deadline_at=datetime.now(UTC) + timedelta(minutes=5),
    )


async def test_sequenceNo_는_execution_안에서_1부터_단조_증가한다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    c = ctx()
    await publisher.job_started(c)
    call = uuid.uuid4()
    await publisher.tool_started(c, call, "STOCK_PRICE_LOOKUP", "조회 중")
    await publisher.tool_completed(c, call, "STOCK_PRICE_LOOKUP", "완료")
    await publisher.job_completed(c, "답", None)

    assert [s.body["sequenceNo"] for s in sink.sent] == [1, 2, 3, 4]
    assert len({s.body["executionId"] for s in sink.sent}) == 1


async def test_같은_이벤트_재시도는_같은_eventId_를_쓴다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """💰 명세 §11. Java 가 eventId 로 중복을 걸러내므로 재시도마다 새 UUID 면 두 번 반영된다."""
    sink.fail_first = 2
    await publisher.job_started(ctx())

    assert sink.attempts == 3
    assert len(sink.sent) == 1
    # 재시도로 sequenceNo 가 늘어나면 안 된다 — 같은 logical event 다.
    assert sink.sent[0].body["sequenceNo"] == 1


async def test_재시도를_다_쓰면_PublishError(publisher: AiEventPublisher, sink: FakeSink) -> None:
    sink.fail_first = PUBLISH_ATTEMPTS
    with pytest.raises(PublishError):
        await publisher.job_started(ctx())
    assert sink.sent == []


async def test_토픽과_key_가_맞다(publisher: AiEventPublisher, sink: FakeSink) -> None:
    await publisher.job_started(ctx())
    assert sink.sent[0].topic == "ai.chat.events"
    assert sink.sent[0].key == b"100"


async def test_승인안_없는_완료는_approval_키를_빼고_보낸다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """`approval: null` 을 보내지 않는다. Java 에서 null 과 부재는 다르게 읽힐 수 있다."""
    await publisher.job_completed(ctx(), "답", None)
    assert sink.sent[0].body["payload"] == {"finalAnswer": "답"}


async def test_PublishError_는_보내려던_이벤트를_들고_있다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    sink.fail_first = PUBLISH_ATTEMPTS
    with pytest.raises(PublishError) as e:
        await publisher.job_completed(ctx(), "답", None)
    assert e.value.event.event_type == "AI_JOB_COMPLETED"
    assert e.value.event.payload == {"finalAnswer": "답"}


async def test_resend_는_같은_바이트를_그대로_보낸다(
    publisher: AiEventPublisher, sink: FakeSink
) -> None:
    """💰 §11. eventId·executionId·sequenceNo 가 바뀌면 Java 가 같은 답을 두 번 저장한다."""
    sink.fail_first = PUBLISH_ATTEMPTS
    with pytest.raises(PublishError) as e:
        await publisher.job_completed(ctx(), "답", None)
    failed_event = e.value.event

    sink.fail_first = 0
    await publisher.resend(failed_event)

    assert len(sink.sent) == 1
    assert sink.sent[0].value == failed_event.kafka_value()
    assert sink.sent[0].key == failed_event.kafka_key()
    assert sink.sent[0].body["eventId"] == str(failed_event.event_id)
    assert sink.sent[0].body["sequenceNo"] == failed_event.sequence_no
