"""`python -m app.worker` — Kafka 컨슈머 + k8s probe 용 /health.

HTTP `/chat` 서버(`uvicorn app.main:app`)와 **다른 프로세스**다. 같은 이미지에 CMD 만
다르다. 컨슈머 수는 LLM 동시 호출 한도에 묶이고 HTTP 는 그럴 이유가 없어서, 한 프로세스에
섞으면 스케일 축이 엉킨다 (2026-09-18 결정).

/health 는 컨슈머 루프가 살아 있는지만 본다. 브로커 연결 여부까지 보면 Kafka 가 잠깐
흔들릴 때 k8s 가 파드를 죽여 상황을 악화시킨다.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

import uvicorn
from fastapi import FastAPI

from app.config import get_settings
from app.worker.consumer import Worker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("app.worker")


def _health_app(worker: Worker) -> FastAPI:
    app = FastAPI(title="4dollars agent-worker", docs_url=None, redoc_url=None)

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {"status": "ok" if worker.running else "stopping", "processed": worker.processed}

    return app


async def main() -> None:
    settings = get_settings()
    worker = Worker(settings)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.request_stop)
        except NotImplementedError:  # Windows 로컬 — Ctrl+C 는 KeyboardInterrupt 로 온다
            pass

    server = uvicorn.Server(
        uvicorn.Config(
            _health_app(worker),
            host="0.0.0.0",
            port=settings.worker_health_port,
            log_level="warning",
        )
    )
    health_task = asyncio.create_task(server.serve())
    try:
        await worker.run()
    finally:
        server.should_exit = True
        await health_task


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
