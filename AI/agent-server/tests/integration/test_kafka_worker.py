"""실 Kafka 를 통과하는 워커 왕복. 브로커가 없으면 건너뛴다.

    docker compose -f C:/ssafy/workspace/infra/kafka-local/docker-compose.yaml up -d
    uv run pytest tests/integration/test_kafka_worker.py -v

LLM·MCP 는 부르지 않는다 — runner 를 가짜로 바꿔 **Kafka 경계**만 본다: consume →
publish 순서·key·직렬화·커밋. 그래프 자체는 단위 테스트가 덮는다.
"""

from __future__ import annotations

import asyncio
import json
import socket
import uuid

import pytest
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer

from app.config import Settings
from app.schemas import AgentResult
from app.worker import handler
from app.worker.consumer import Worker
from tests.unit.worker.conftest import request_json


def _broker_reachable(bootstrap: str) -> bool:
    host, _, port = bootstrap.partition(":")
    try:
        with socket.create_connection((host, int(port or 9092)), timeout=1):
            return True
    except OSError:
        return False


SETTINGS = Settings()
pytestmark = pytest.mark.skipif(
    not _broker_reachable(SETTINGS.kafka_bootstrap_servers),
    reason=f"Kafka 없음 ({SETTINGS.kafka_bootstrap_servers}). infra/kafka-local 참조",
)


@pytest.fixture
def topics() -> Settings:
    """테스트마다 새 토픽·그룹. 이전 실행의 레코드가 섞이지 않는다."""
    suffix = uuid.uuid4().hex[:8]
    return SETTINGS.model_copy(
        update={
            "kafka_request_topic": f"test.ai.chat.request.{suffix}",
            "kafka_events_topic": f"test.ai.chat.events.{suffix}",
            "kafka_consumer_group": f"test-ai-chat-workers-{suffix}",
        }
    )


async def _publish(settings: Settings, raw: str, key: str) -> None:
    producer = AIOKafkaProducer(bootstrap_servers=settings.kafka_bootstrap_servers)
    await producer.start()
    try:
        await producer.send_and_wait(
            settings.kafka_request_topic, key=key.encode(), value=raw.encode()
        )
    finally:
        await producer.stop()


async def _collect(settings: Settings, expected: int, timeout: float = 20) -> list[dict]:
    consumer = AIOKafkaConsumer(
        settings.kafka_events_topic,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        auto_offset_reset="earliest",
    )
    await consumer.start()
    out: list[dict] = []
    try:
        async with asyncio.timeout(timeout):
            async for record in consumer:
                out.append({"key": record.key, **json.loads(record.value)})
                if len(out) >= expected:
                    break
    finally:
        await consumer.stop()
    return out


async def _run_worker_until(worker: Worker, processed: int, timeout: float = 20) -> None:
    task = asyncio.create_task(worker.run())
    try:
        async with asyncio.timeout(timeout):
            while worker.processed < processed:
                await asyncio.sleep(0.1)
    finally:
        worker.request_stop()
        await task


async def test_요청_하나가_STARTED_와_COMPLETED_로_돌아온다(
    topics: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_runner(snapshot, **kwargs):  # type: ignore[no-untyped-def]
        return AgentResult(reply=f"echo: {snapshot.current_message.content}", thread_id="t")

    monkeypatch.setattr(handler.orchestrator, "run_execution", fake_runner)

    await _publish(topics, request_json(chat_id=7, ai_job_id=3, message="안녕"), key="7")
    await _run_worker_until(Worker(topics), processed=1)

    events = await _collect(topics, expected=2)
    assert [e["eventType"] for e in events] == ["AI_JOB_STARTED", "AI_JOB_COMPLETED"]
    assert all(e["key"] == b"7" for e in events), "Java 는 key != chatId 면 거절한다"
    assert events[1]["payload"]["finalAnswer"] == "echo: 안녕"
    assert events[0]["executionId"] == events[1]["executionId"]
    assert [e["sequenceNo"] for e in events] == [1, 2]


async def test_만료된_요청은_LLM_없이_FAILED_TIMEOUT(
    topics: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    async def fake_runner(snapshot, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(1)
        return AgentResult(reply="x", thread_id="t")

    monkeypatch.setattr(handler.orchestrator, "run_execution", fake_runner)

    from datetime import timedelta

    await _publish(topics, request_json(deadline_in=timedelta(seconds=-5)), key="100")
    await _run_worker_until(Worker(topics), processed=1)

    events = await _collect(topics, expected=1)
    assert events[0]["eventType"] == "AI_JOB_FAILED"
    assert events[0]["payload"]["terminalCode"] == "AI_JOB_TIMEOUT"
    assert calls == []


async def test_커밋된_레코드는_재기동_후_다시_처리되지_않는다(
    topics: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§26. terminal 이벤트 뒤 커밋했으니 같은 그룹으로 다시 떠도 재실행이 없어야 한다."""
    async def fake_runner(snapshot, **kwargs):  # type: ignore[no-untyped-def]
        return AgentResult(reply="x", thread_id="t")

    monkeypatch.setattr(handler.orchestrator, "run_execution", fake_runner)

    await _publish(topics, request_json(), key="100")
    await _run_worker_until(Worker(topics), processed=1)

    second = Worker(topics)
    task = asyncio.create_task(second.run())
    await asyncio.sleep(3)  # 재전달이 있었다면 이 안에 처리됐다
    second.request_stop()
    await task

    assert second.processed == 0
    events = await _collect(topics, expected=2, timeout=5)
    assert len(events) == 2, "execution 이 두 번 돌면 이벤트가 4개다"
