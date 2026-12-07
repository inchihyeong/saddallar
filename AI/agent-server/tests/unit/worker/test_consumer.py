"""consumer — 커밋 규칙과 terminal 재전송. 실제 Kafka 는 통합 테스트(브로커 있을 때만)."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from aiokafka import TopicPartition
from aiokafka.errors import CommitFailedError, IllegalStateError, KafkaError

from app.config import Settings
from app.worker import consumer as consumer_module
from app.worker import handler
from app.worker.consumer import Worker
from app.worker.context import ExecutionContext
from app.worker.events import AiEvent
from app.worker.handler import HandleResult, Outcome
from app.worker.publisher import AiEventPublisher
from tests.unit.worker.conftest import FakeSink


@dataclass
class FakeConsumer:
    commits: list[dict[TopicPartition, int]] = field(default_factory=list)
    seeks: list[tuple[TopicPartition, int]] = field(default_factory=list)
    assigned: set[TopicPartition] | None = None  # None = 모든 파티션 소유
    commit_error: Exception | None = None
    seek_error: Exception | None = None

    def assignment(self) -> set[TopicPartition]:
        return {TP} if self.assigned is None else self.assigned

    async def commit(self, offsets: dict[TopicPartition, int]) -> None:
        if self.commit_error is not None:
            raise self.commit_error
        self.commits.append(offsets)

    def seek(self, tp: TopicPartition, offset: int) -> None:
        if self.seek_error is not None:
            raise self.seek_error
        self.seeks.append((tp, offset))


@dataclass
class Record:
    value: bytes
    offset: int


TP = TopicPartition("ai.chat.request", 0)


def terminal_event(seq: int = 2, answer: str = "답") -> AiEvent:
    return AiEvent(
        event_id=uuid.uuid4(),
        event_type="AI_JOB_COMPLETED",
        occurred_at="2026-09-20T12:00:00.000Z",
        chat_id=100,
        ai_job_id=500,
        execution_id=uuid.uuid4(),
        sequence_no=seq,
        payload={"finalAnswer": answer},
    )


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """대기 시간을 기록만 하고 실제로 자지 않는다."""
    waited: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(consumer_module, "_wait", fake_sleep)
    return waited


@pytest.fixture
def worker(sleeps: list[float]) -> tuple[Worker, FakeConsumer]:
    w = Worker(Settings())
    fake = FakeConsumer()
    w._consumer = fake  # type: ignore[assignment]
    return w, fake


class HandleStub:
    def __init__(self, *results: HandleResult) -> None:
        self.results = list(results)
        self.calls = 0

    async def __call__(self, raw: Any, publisher: Any) -> HandleResult:
        self.calls += 1
        return self.results.pop(0)


def stub_handle(monkeypatch: pytest.MonkeyPatch, *results: HandleResult) -> HandleStub:
    stub = HandleStub(*results)
    monkeypatch.setattr(handler, "handle", stub)
    return stub


# --- 커밋 규칙 --------------------------------------------------------------


@pytest.mark.parametrize("outcome", [Outcome.COMPLETED, Outcome.FAILED, Outcome.SKIPPED])
async def test_terminal_이_나갔거나_건너뛴_레코드는_다음_오프셋으로_커밋한다(
    worker: tuple[Worker, FakeConsumer],
    monkeypatch: pytest.MonkeyPatch,
    outcome: Outcome,
    publisher: AiEventPublisher,
) -> None:
    w, fake = worker
    stub_handle(monkeypatch, HandleResult(outcome))

    await w._process(TP, Record(b"{}", offset=41), publisher)

    assert fake.commits == [{TP: 42}]
    assert fake.seeks == []


async def test_terminal_publish_실패면_커밋하지_않고_되감는다(
    worker: tuple[Worker, FakeConsumer],
    monkeypatch: pytest.MonkeyPatch,
    publisher: AiEventPublisher,
) -> None:
    """💰 명세 §26. 커밋하면 Java 가 그 Job 을 영원히 PROCESSING 으로 본다."""
    w, fake = worker
    stub_handle(monkeypatch, HandleResult(Outcome.PUBLISH_FAILED, terminal_event()))

    await w._process(TP, Record(b"{}", offset=41), publisher)

    assert fake.commits == []
    assert fake.seeks == [(TP, 41)]


# --- 재전송 (리뷰 반영 2026-09-20) --------------------------------------------


async def test_되감긴_레코드는_handler_없이_같은_이벤트를_그대로_재전송한다(
    worker: tuple[Worker, FakeConsumer],
    monkeypatch: pytest.MonkeyPatch,
    publisher: AiEventPublisher,
    sink: FakeSink,
) -> None:
    """💰 LLM 을 다시 돌리지 않고, eventId·sequenceNo 가 바뀌지 않고, STARTED 가 두 번 안 나간다."""
    w, fake = worker
    event = terminal_event(seq=4, answer="첫 실행의 답")
    stub = stub_handle(monkeypatch, HandleResult(Outcome.PUBLISH_FAILED, event))
    record = Record(b"{}", offset=41)

    await w._process(TP, record, publisher)  # 1차: handler → 실패 → pending
    assert stub.calls == 1 and fake.commits == []

    await w._process(TP, record, publisher)  # 2차: 되감겨 온 같은 레코드

    assert stub.calls == 1, "handler(LLM) 를 다시 타면 안 된다"
    assert sink.types() == ["AI_JOB_COMPLETED"], "STARTED 없이 terminal 만 나간다"
    sent = sink.sent[0]
    assert sent.value == event.kafka_value(), "바이트가 같아야 Java 가 중복으로 안 본다"
    assert sent.body["eventId"] == str(event.event_id)
    assert sent.body["sequenceNo"] == 4
    assert fake.commits == [{TP: 42}]
    assert w._pending == {} and w._retries == {}


async def test_재전송도_실패하면_다시_되감고_대기는_지수로_는다(
    worker: tuple[Worker, FakeConsumer],
    monkeypatch: pytest.MonkeyPatch,
    publisher: AiEventPublisher,
    sink: FakeSink,
    sleeps: list[float],
) -> None:
    w, fake = worker
    stub_handle(monkeypatch, HandleResult(Outcome.PUBLISH_FAILED, terminal_event()))
    sink.fail_types = {"AI_JOB_COMPLETED"}
    record = Record(b"{}", offset=41)

    for _ in range(6):
        await w._process(TP, record, publisher)

    assert fake.commits == []
    assert len(fake.seeks) == 6
    assert sleeps == [5.0, 10.0, 20.0, 20.0, 20.0, 20.0], "5초부터 2배씩, 20초 상한"


async def test_다른_오프셋은_별개_레코드다(
    worker: tuple[Worker, FakeConsumer],
    monkeypatch: pytest.MonkeyPatch,
    publisher: AiEventPublisher,
) -> None:
    """키가 aiJobId 면 Java outbox 가 같은 요청을 두 번 보냈을 때 한 실행으로 섞인다."""
    w, fake = worker
    first, second = terminal_event(answer="A"), terminal_event(answer="B")
    stub = stub_handle(
        monkeypatch,
        HandleResult(Outcome.PUBLISH_FAILED, first),
        HandleResult(Outcome.PUBLISH_FAILED, second),
    )

    await w._process(TP, Record(b"{}", offset=41), publisher)
    await w._process(TP, Record(b"{}", offset=42), publisher)  # 같은 aiJobId 여도 다른 레코드

    assert stub.calls == 2
    assert set(w._pending) == {("ai.chat.request", 0, 41), ("ai.chat.request", 0, 42)}


async def test_재전송은_deadline_을_다시_보지_않는다(
    worker: tuple[Worker, FakeConsumer],
    monkeypatch: pytest.MonkeyPatch,
    publisher: AiEventPublisher,
    sink: FakeSink,
) -> None:
    """기한 안에 만든 정상 답을, 재전송이 늦었다고 TIMEOUT 으로 바꾸면 안 된다.
    늦은 결과를 받을지는 Java terminal guard 가 정한다 (§30)."""
    w, fake = worker
    # 이벤트를 만든 시점은 deadline 안이었다고 가정. 재전송 시점엔 한참 지났다.
    ctx = ExecutionContext(
        chat_id=100, ai_job_id=500, user_id=1, user_message_id=1,
        request_event_id=uuid.uuid4(),
        deadline_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    event = AiEvent(
        event_id=uuid.uuid4(),
        event_type="AI_JOB_COMPLETED",
        occurred_at="2026-09-20T12:00:00.000Z",
        chat_id=ctx.chat_id,
        ai_job_id=ctx.ai_job_id,
        execution_id=ctx.execution_id,
        sequence_no=2, payload={"finalAnswer": "기한 안에 만든 답"},
    )
    stub_handle(monkeypatch, HandleResult(Outcome.PUBLISH_FAILED, event))
    record = Record(b"{}", offset=41)

    await w._process(TP, record, publisher)
    await w._process(TP, record, publisher)

    assert sink.types() == ["AI_JOB_COMPLETED"]
    assert sink.sent[0].body["payload"] == {"finalAnswer": "기한 안에 만든 답"}


async def test_pending_상한을_넘으면_가장_오래된_것을_버린다(
    worker: tuple[Worker, FakeConsumer],
    monkeypatch: pytest.MonkeyPatch,
    publisher: AiEventPublisher,
) -> None:
    w, fake = worker
    monkeypatch.setattr(consumer_module, "PENDING_LIMIT", 2)
    stub_handle(
        monkeypatch,
        *[HandleResult(Outcome.PUBLISH_FAILED, terminal_event()) for _ in range(3)],
    )

    for offset in (1, 2, 3):
        await w._process(TP, Record(b"{}", offset=offset), publisher)

    assert set(k[2] for k in w._pending) == {2, 3}, "오프셋 1 이 버려진다"


# --- 설정 -------------------------------------------------------------------


def test_max_poll_records_기본은_1이다() -> None:
    """LLM 동시 호출 = 이 값. 기본값이 커지면 GMS 크레딧이 폭발한다."""
    assert Settings().kafka_max_poll_records == 1


def test_토픽_그룹_기본값은_Java_상수와_같다() -> None:
    """BE `AiKafkaTopics`·명세 §3. 글자 하나 다르면 아무것도 안 온다."""
    s = Settings()
    assert s.kafka_request_topic == "ai.chat.request"
    assert s.kafka_events_topic == "ai.chat.events"
    assert s.kafka_consumer_group == "ai-chat-workers"


# --- rebalance 로 파티션을 잃은 경우 ------------------------------------------
# 실측(E1 graceful 종료 실험): 처리 중 rebalance 후 commit 이 IllegalStateError 로
# 프로세스를 끝냈고, 재시작이 다시 rebalance 를 불러 worker 3개가 연쇄 재시작했다.


@pytest.mark.parametrize(
    "error",
    [IllegalStateError("Partition is not assigned"), CommitFailedError("rebalanced")],
)
async def test_처리_후_파티션을_잃어_커밋이_실패해도_워커는_죽지_않는다(
    worker: tuple[Worker, FakeConsumer],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    publisher: AiEventPublisher,
) -> None:
    w, fake = worker
    fake.commit_error = error
    stub_handle(monkeypatch, HandleResult(Outcome.COMPLETED))

    await w._process(TP, Record(b"{}", 41), publisher)

    assert w.processed == 1
    assert fake.commits == []


async def test_재전송_후_커밋이_실패해도_pending_은_정리된다(
    worker: tuple[Worker, FakeConsumer], publisher: AiEventPublisher
) -> None:
    w, fake = worker
    key = (TP.topic, TP.partition, 41)
    w._pending[key] = terminal_event()
    fake.commit_error = IllegalStateError("Partition is not assigned")

    await w._process(TP, Record(b"{}", 41), publisher)

    assert key not in w._pending


async def test_파티션을_잃어_되감기가_실패하면_pending_을_버리고_기다리지_않는다(
    worker: tuple[Worker, FakeConsumer],
    monkeypatch: pytest.MonkeyPatch,
    sleeps: list[float],
    publisher: AiEventPublisher,
) -> None:
    w, fake = worker
    fake.seek_error = IllegalStateError("No current assignment for partition")
    stub_handle(monkeypatch, HandleResult(Outcome.PUBLISH_FAILED, terminal_event=terminal_event()))

    await w._process(TP, Record(b"{}", 41), publisher)

    assert w._pending == {} and w._retries == {}
    assert sleeps == []


async def test_소유하지_않는_파티션의_레코드는_실행하지_않는다(
    worker: tuple[Worker, FakeConsumer], monkeypatch: pytest.MonkeyPatch, publisher: AiEventPublisher
) -> None:
    w, fake = worker
    fake.assigned = set()
    stub = stub_handle(monkeypatch, HandleResult(Outcome.COMPLETED))

    await w._process(TP, Record(b"{}", 41), publisher)

    assert stub.calls == 0 and fake.commits == [] and w.processed == 0


async def test_파티션_상실이_아닌_Kafka_오류는_여전히_드러낸다(
    worker: tuple[Worker, FakeConsumer], monkeypatch: pytest.MonkeyPatch, publisher: AiEventPublisher
) -> None:
    w, fake = worker
    fake.commit_error = KafkaError("broker unavailable")
    stub_handle(monkeypatch, HandleResult(Outcome.COMPLETED))

    with pytest.raises(KafkaError):
        await w._process(TP, Record(b"{}", 41), publisher)
