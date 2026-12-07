"""aiokafka 어댑터 — consume → handle → (terminal 확인 후) commit.

여기엔 Kafka 얘기만 있다. 무엇을 어떻게 처리하는지는 `handler.py` 다.

커밋 규칙 (명세 §26):
    auto-commit 끔. handler 가 terminal 이벤트를 **보낸 뒤에만** 그 레코드를 커밋한다.
    PUBLISH_FAILED 면 커밋하지 않고 같은 오프셋으로 되감아 잠시 뒤 다시 처리한다 —
    Java 가 Job 을 영원히 PROCESSING 으로 보게 두지 않는다.

💰 되감은 레코드는 **handler 를 다시 타지 않는다.** 처음 처리 때 만들어 둔 terminal 이벤트를
`_pending` 에 (topic, partition, offset) 키로 들고 있다가 **그 바이트를 그대로 재전송**한다.
    - LLM 을 다시 돌리지 않는다. Kafka 가 5분 죽어 있으면 같은 질문을 15번 돌릴 뻔했다
    - eventId·sequenceNo 가 그대로다 (§11). 새로 만들면 Java 가 같은 답을 두 번 저장한다
    - AI_JOB_STARTED 가 두 번 나가지 않는다
    - deadline 을 다시 보지 않는다. 기한 안에 만든 정상 답을 재전송이 늦었다고 TIMEOUT 으로
      바꾸면 안 된다. 늦은 결과를 받을지는 Java terminal guard 가 정한다 (§30)
키가 aiJobId 가 아닌 이유 — 우리가 재시도하는 건 "같은 Kafka 레코드의 전송"이다. Java outbox 가
같은 요청을 두 레코드로 보낼 수 있고 그건 명세상 별개 execution 이다.

되감기 대기는 5→10→20초(상한). 재전송은 LLM 없이 메모리에서 꺼내 보내는 것뿐이라 비용이 거의
없고, 상한이 짧을수록 브로커가 살아났을 때 빨리 복구된다.

💰 `max_poll_records` = 이 워커의 동시 LLM 호출 수다. 파티션은 chatId 키라 한 대화의
요청은 한 컨슈머에 순서대로 오고, 우리는 레코드를 **하나씩 순차로** 처리한다.
"""

from __future__ import annotations

import asyncio
import logging

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.errors import CommitFailedError, IllegalStateError, RebalanceInProgressError

from app.config import Settings, get_settings
from app.worker import handler
from app.worker.events import AiEvent
from app.worker.publisher import AiEventPublisher, PublishError

logger = logging.getLogger(__name__)

# terminal 이벤트를 못 보냈을 때 같은 레코드를 다시 시도하기 전 대기. 시도마다 2배, 상한까지.
REPROCESS_BACKOFF_SECONDS = 5.0
REPROCESS_BACKOFF_MAX_SECONDS = 20.0
# _pending 상한. 되감기 구조상 파티션당 하나만 막히므로 실제론 이보다 훨씬 작다. 보험이다.
PENDING_LIMIT = 256

RecordKey = tuple[str, int, int]  # (topic, partition, offset)

# rebalance 로 파티션을 잃었을 때 commit/seek 이 던지는 예외. 새 소유자가 같은 레코드를
# 다시 처리하므로(at-least-once, 결과 중복은 Java terminal guard 가 막는다) 여기서 죽지 않고
# 그 레코드만 포기한다. 그 밖의 KafkaError 는 지금처럼 프로세스를 끝내 드러낸다.
PARTITION_LOST_ERRORS = (IllegalStateError, CommitFailedError, RebalanceInProgressError)


class KafkaSink:
    """`EventSink` 구현. `send_and_wait` 로 브로커 ack 까지 기다린다.

    fire-and-forget `send()` 면 "보냈다"가 거짓이 되어 커밋 규칙이 무너진다.
    """

    def __init__(self, producer: AIOKafkaProducer) -> None:
        self._producer = producer

    async def send(self, topic: str, key: bytes, value: bytes) -> None:
        await self._producer.send_and_wait(topic, value=value, key=key)


class Worker:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._stop = asyncio.Event()
        self._consumer: AIOKafkaConsumer | None = None
        self._producer: AIOKafkaProducer | None = None
        self._publisher: AiEventPublisher | None = None
        # terminal 을 못 보낸 레코드 → 만들어 둔 이벤트. 재처리 때 이걸 그대로 다시 보낸다.
        self._pending: dict[RecordKey, AiEvent] = {}
        self._retries: dict[RecordKey, int] = {}
        self.processed = 0

    @property
    def running(self) -> bool:
        return self._consumer is not None and not self._stop.is_set()

    def request_stop(self) -> None:
        """SIGTERM. 처리 중인 레코드는 끝까지 간다 — 중간에 끊으면 terminal 이벤트가 안 나간다."""
        self._stop.set()

    async def run(self) -> None:
        s = self._settings
        self._producer = AIOKafkaProducer(
            bootstrap_servers=s.kafka_bootstrap_servers,
            acks="all",
            enable_idempotence=True,
        )
        self._consumer = AIOKafkaConsumer(
            s.kafka_request_topic,
            bootstrap_servers=s.kafka_bootstrap_servers,
            group_id=s.kafka_consumer_group,
            enable_auto_commit=False,
            auto_offset_reset="earliest",
            max_poll_records=s.kafka_max_poll_records,
        )
        self._publisher = AiEventPublisher(KafkaSink(self._producer), s.kafka_events_topic)
        publisher = self._publisher

        await self._producer.start()
        await self._consumer.start()
        logger.info(
            "kafka worker started",
            extra={
                "event": "worker_started",
                "topic": s.kafka_request_topic,
                "group": s.kafka_consumer_group,
                "bootstrap": s.kafka_bootstrap_servers,
            },
        )
        try:
            await self._loop(publisher)
        finally:
            await self._consumer.stop()
            await self._producer.stop()
            logger.info("kafka worker stopped", extra={"event": "worker_stopped"})

    async def _loop(self, publisher: AiEventPublisher) -> None:
        assert self._consumer is not None
        while not self._stop.is_set():
            # getmany 로 폴링해야 stop 신호를 주기적으로 볼 수 있다. `async for` 는 레코드가
            # 없으면 영원히 기다려서 SIGTERM 이 안 먹는다.
            batches = await self._consumer.getmany(timeout_ms=1000)
            for tp, records in batches.items():
                for record in records:
                    await self._process(tp, record, publisher)
                    if self._stop.is_set():
                        return

    async def _process(self, tp: TopicPartition, record, publisher: AiEventPublisher) -> None:  # type: ignore[no-untyped-def]
        assert self._consumer is not None
        key: RecordKey = (tp.topic, tp.partition, record.offset)

        if tp not in self._consumer.assignment():
            # rebalance 전에 받아 둔 레코드다. 새 소유자가 처리하므로 실행하지 않는다.
            self._forget(key)
            logger.warning("record skipped; partition no longer assigned",
                           extra={"event": "worker_record_skipped_partition_revoked",
                                  "partition": tp.partition, "offset": record.offset})
            return

        pending = self._pending.get(key)
        if pending is not None:
            # 되감긴 레코드. 실행은 이미 끝났고 전송만 남았다.
            try:
                await publisher.resend(pending)
            except PublishError:
                await self._defer(tp, record.offset, key)
                return
            self._forget(key)
            await self._commit(tp, record.offset)
            return

        result = await handler.handle(record.value, publisher)
        self.processed += 1

        if result.commit:
            await self._commit(tp, record.offset)
            return

        assert result.terminal_event is not None
        if len(self._pending) >= PENDING_LIMIT:
            # 여기 오면 파티션 수백 개가 동시에 막힌 것이다. 가장 오래된 것을 버린다 —
            # 그 레코드는 재처리 때 handler 를 다시 타서 새 execution 으로 간다 (§27 허용).
            oldest = next(iter(self._pending))
            logger.error("pending terminal events over limit; dropping oldest",
                         extra={"event": "worker_pending_overflow", "dropped": list(oldest)})
            self._forget(oldest)
        self._pending[key] = result.terminal_event
        await self._defer(tp, record.offset, key)

    async def _defer(self, tp: TopicPartition, offset: int, key: RecordKey) -> None:
        """되감고 기다린다. 다음 getmany 가 같은 레코드를 다시 준다."""
        assert self._consumer is not None
        attempt = self._retries.get(key, 0) + 1
        self._retries[key] = attempt
        wait = min(REPROCESS_BACKOFF_SECONDS * (2 ** (attempt - 1)), REPROCESS_BACKOFF_MAX_SECONDS)
        logger.error(
            "terminal event not published; will resend",
            extra={
                "event": "worker_reprocess",
                "partition": tp.partition,
                "offset": offset,
                "attempt": attempt,
                "waitSeconds": wait,
            },
        )
        try:
            self._consumer.seek(tp, offset)
        except PARTITION_LOST_ERRORS:
            # 파티션을 잃어 되감을 수 없다. 새 소유자가 handler 부터 다시 탄다 (§27 허용).
            self._forget(key)
            logger.warning("reprocess skipped; partition no longer assigned",
                           extra={"event": "worker_defer_skipped_partition_revoked",
                                  "partition": tp.partition, "offset": offset})
            return
        await _wait(wait)

    async def _commit(self, tp: TopicPartition, offset: int) -> None:
        """처리 끝난 레코드를 커밋한다. 그 사이 rebalance 로 파티션을 잃었으면 포기한다."""
        assert self._consumer is not None
        try:
            await self._consumer.commit({tp: offset + 1})
        except PARTITION_LOST_ERRORS as error:
            logger.warning("commit skipped; partition no longer assigned",
                           extra={"event": "worker_commit_skipped_partition_revoked",
                                  "partition": tp.partition, "offset": offset,
                                  "error": type(error).__name__})

    def _forget(self, key: RecordKey) -> None:
        self._pending.pop(key, None)
        self._retries.pop(key, None)


async def _wait(seconds: float) -> None:
    """되감기 대기. 테스트가 이것만 바꿔 끼운다 — publisher 의 재시도 sleep 과 섞이지 않게."""
    await asyncio.sleep(seconds)
