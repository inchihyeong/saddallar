"""워커 테스트 공용 — 가짜 Kafka sink 와 요청 픽스처.

`FakeSink` 는 Java 가 받을 바이트 그대로를 모은다. 테스트는 그걸 다시 JSON 으로 풀어
Java 파서(`AiChatEventParser`)가 거절하지 않을 모양인지 본다.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.worker.publisher import AiEventPublisher

EVENTS_TOPIC = "ai.chat.events"


@dataclass
class Sent:
    topic: str
    key: bytes
    value: bytes

    @property
    def body(self) -> dict[str, Any]:
        return json.loads(self.value)

    @property
    def type(self) -> str:
        return self.body["eventType"]


@dataclass
class FakeSink:
    sent: list[Sent] = field(default_factory=list)
    # 앞에서부터 이만큼의 send 를 실패시킨다. publish 재시도 검증용.
    fail_first: int = 0
    # 특정 eventType 의 send 를 항상 실패시킨다.
    fail_types: set[str] = field(default_factory=set)
    attempts: int = 0

    async def send(self, topic: str, key: bytes, value: bytes) -> None:
        self.attempts += 1
        body = json.loads(value)
        if self.fail_first > 0:
            self.fail_first -= 1
            raise ConnectionError("broker unavailable")
        if body["eventType"] in self.fail_types:
            raise ConnectionError("broker unavailable")
        self.sent.append(Sent(topic, key, value))

    def types(self) -> list[str]:
        return [s.type for s in self.sent]

    def last(self, event_type: str) -> Sent:
        return next(s for s in reversed(self.sent) if s.type == event_type)


@pytest.fixture
def sink() -> FakeSink:
    return FakeSink()


@pytest.fixture
def publisher(sink: FakeSink) -> AiEventPublisher:
    return AiEventPublisher(sink, EVENTS_TOPIC)


@pytest.fixture(autouse=True)
def no_publish_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """재시도 sleep 을 없앤다. 테스트가 1.5초씩 기다릴 이유가 없다."""
    monkeypatch.setattr("app.worker.publisher.PUBLISH_BACKOFF_SECONDS", 0)


def request_json(
    *,
    chat_id: int = 100,
    ai_job_id: int = 500,
    user_id: int = 42,
    message: str = "삼성전자 분석해줘",
    deadline_in: timedelta = timedelta(minutes=5),
    recent: list[tuple[str, str]] | None = None,
    summary: str | None = None,
    **overrides: Any,
) -> str:
    """Java `AiResponseRequestedEventFactory` 가 만드는 모양."""
    now = datetime.now(UTC)
    recent_messages = [
        {"messageId": 900 + i, "role": role, "content": content}
        for i, (role, content) in enumerate(recent or [])
    ]
    doc: dict[str, Any] = {
        "eventId": str(uuid.uuid4()),
        "eventType": "AI_RESPONSE_REQUESTED",
        "eventVersion": 1,
        "occurredAt": now.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "producer": "backend",
        "chatId": chat_id,
        "aiJobId": ai_job_id,
        "payload": {
            "userId": user_id,
            "userMessageId": 1000,
            "deadlineAt": (now + deadline_in).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "context": {
                "summary": summary,
                "recentMessages": recent_messages,
                "currentMessage": {"messageId": 1000, "role": "USER", "content": message},
            },
        },
    }
    doc.update(overrides)
    return json.dumps(doc, ensure_ascii=False)
