"""Java 없이 워커를 두드려 보는 개발 스크립트.

    uv run python scripts/kafka_dev.py send "내 잔고 얼마야"   # Java 요청을 흉내내 publish
    uv run python scripts/kafka_dev.py tail                     # ai.chat.events 를 계속 출력
    uv run python scripts/kafka_dev.py send "..." --chat 7 --job 3 --user 1

send 는 Java `AiResponseRequestedEventFactory` 가 만드는 모양 그대로다. tail 은 Java
컨슈머 자리에서 보는 것이라, 여기 찍히는 게 그대로 Java 파서로 들어간다고 보면 된다.

🔒 tail 은 finalAnswer 를 콘솔에 그대로 찍는다. 로컬 확인용이다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # scripts/ 에서 app 을 찾게
from app.config import get_settings  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # Windows cp949


def build_request(
    message: str, *, chat_id: int, job_id: int, user_id: int, deadline_seconds: int
) -> dict:
    now = datetime.now(UTC)
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"  # noqa: E731
    return {
        "eventId": str(uuid.uuid4()),
        "eventType": "AI_RESPONSE_REQUESTED",
        "eventVersion": 1,
        "occurredAt": iso(now),
        "producer": "backend",
        "chatId": chat_id,
        "aiJobId": job_id,
        "payload": {
            "userId": user_id,
            "userMessageId": 1000,
            "deadlineAt": iso(now + timedelta(seconds=deadline_seconds)),
            "context": {
                "summary": None,
                "recentMessages": [],
                "currentMessage": {"messageId": 1000, "role": "USER", "content": message},
            },
        },
    }


async def send(args: argparse.Namespace) -> None:
    s = get_settings()
    doc = build_request(
        args.message,
        chat_id=args.chat,
        job_id=args.job,
        user_id=args.user,
        deadline_seconds=args.deadline,
    )
    producer = AIOKafkaProducer(bootstrap_servers=s.kafka_bootstrap_servers)
    await producer.start()
    try:
        await producer.send_and_wait(
            s.kafka_request_topic,
            key=str(args.chat).encode(),
            value=json.dumps(doc, ensure_ascii=False).encode(),
        )
    finally:
        await producer.stop()
    print(
        f"sent → {s.kafka_request_topic}  chatId={args.chat} aiJobId={args.job} "
        f"eventId={doc['eventId']}"
    )


async def tail(args: argparse.Namespace) -> None:
    s = get_settings()
    consumer = AIOKafkaConsumer(
        s.kafka_events_topic,
        bootstrap_servers=s.kafka_bootstrap_servers,
        group_id=None,  # 그룹 없이 읽어 워커·Java 오프셋에 영향 주지 않는다
        auto_offset_reset="latest" if not args.from_beginning else "earliest",
    )
    await consumer.start()
    print(f"tailing {s.kafka_events_topic} … (Ctrl+C 로 종료)")
    try:
        async for record in consumer:
            body = json.loads(record.value)
            payload = body.get("payload", {})
            line = f"[{body['eventType']:<17}] job={body['aiJobId']} seq={body['sequenceNo']}"
            if "toolCode" in payload:
                line += f"  {payload['toolCode']}"
            if "publicMessage" in payload:
                line += f"  {payload['publicMessage']}"
            if "terminalCode" in payload:
                line += f"  {payload['terminalCode']}"
            if "finalAnswer" in payload:
                line += "\n    " + payload["finalAnswer"].replace("\n", "\n    ")
            if "approval" in payload:
                line += f"\n    approval={json.dumps(payload['approval'], ensure_ascii=False)}"
            print(line, flush=True)
    finally:
        await consumer.stop()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_send = sub.add_parser("send", help="AI_RESPONSE_REQUESTED 를 publish")
    p_send.add_argument("message")
    p_send.add_argument("--chat", type=int, default=100)
    p_send.add_argument("--job", type=int, default=int(datetime.now().timestamp()) % 100000)
    p_send.add_argument("--user", type=int, default=1, help="시드 사용자는 1")
    p_send.add_argument("--deadline", type=int, default=300, help="초. 음수면 만료 테스트")

    p_tail = sub.add_parser("tail", help="ai.chat.events 출력")
    p_tail.add_argument("--from-beginning", action="store_true")

    args = parser.parse_args()
    try:
        asyncio.run(send(args) if args.command == "send" else tail(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
