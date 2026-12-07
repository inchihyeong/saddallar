"""세션 결속, 단일 실행 및 체크포인트 생명주기 관리.

실제 사용자 소유권은 인증 정보를 가진 BE가 검증한다. 이 모듈은 BE가 전달한
``thread_id ↔ (user_id, chat_id, env)`` 결속의 일관성만 확인한다.
현재 저장소 결정이 나지 않아 결속과 체크포인트는 프로세스 메모리에만 유지된다.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from app.schemas import Env


class SessionBindingMismatchError(RuntimeError):
    """thread/chat 결속이 기존 기록과 다른 경우."""


class SessionBusyError(RuntimeError):
    """같은 thread에서 다른 요청이 이미 실행 중인 경우."""


@dataclass(frozen=True)
class SessionBinding:
    """BE가 소유권을 확인한 뒤 전달하는 내부 세션 결속."""

    user_id: str
    chat_id: str
    thread_id: str
    env: Env

    def __post_init__(self) -> None:
        if not self.user_id.strip():
            raise ValueError("user_id는 비어 있을 수 없습니다.")
        if not self.chat_id.strip():
            raise ValueError("chat_id는 비어 있을 수 없습니다.")
        if not self.thread_id.strip():
            raise ValueError("thread_id는 비어 있을 수 없습니다.")
        if self.env not in ("real", "demo"):
            raise ValueError("env는 real 또는 demo여야 합니다.")


class InMemorySessionManager:
    """단일 프로세스용 세션 결속 및 체크포인트 관리자."""

    def __init__(self, checkpointer: Any | None = None) -> None:
        self.checkpointer = checkpointer if checkpointer is not None else InMemorySaver()
        self._bindings_by_thread: dict[str, SessionBinding] = {}
        self._bindings_by_chat: dict[str, SessionBinding] = {}
        self._active_threads: set[str] = set()
        self._metadata_lock = asyncio.Lock()

    async def validate_and_bind(self, binding: SessionBinding) -> None:
        """새 결속을 기록하거나 기존 양방향 결속과 정확히 일치하는지 확인한다."""
        async with self._metadata_lock:
            thread_binding = self._bindings_by_thread.get(binding.thread_id)
            chat_binding = self._bindings_by_chat.get(binding.chat_id)
            if thread_binding is not None and thread_binding != binding:
                raise SessionBindingMismatchError(
                    "thread_id가 다른 사용자, 대화 또는 환경에 결속되어 있습니다."
                )
            if chat_binding is not None and chat_binding != binding:
                raise SessionBindingMismatchError(
                    "chat_id가 다른 thread, 사용자 또는 환경에 결속되어 있습니다."
                )
            self._bindings_by_thread[binding.thread_id] = binding
            self._bindings_by_chat[binding.chat_id] = binding

    @asynccontextmanager
    async def exclusive(self, thread_id: str) -> AsyncIterator[None]:
        """thread 단위 실행권을 즉시 획득하고 대기 대신 SESSION_BUSY를 노출한다."""
        async with self._metadata_lock:
            if thread_id in self._active_threads:
                raise SessionBusyError("같은 대화의 요청이 이미 처리 중입니다.")
            self._active_threads.add(thread_id)
        try:
            yield
        finally:
            async with self._metadata_lock:
                self._active_threads.discard(thread_id)

    async def delete(self, binding: SessionBinding) -> None:
        """결속이 일치하고 실행 중이 아닐 때 체크포인트와 결속을 함께 삭제한다."""
        async with self._metadata_lock:
            recorded = self._bindings_by_thread.get(binding.thread_id)
            if recorded is None or recorded != binding:
                raise SessionBindingMismatchError(
                    "일치하는 세션 결속이 없어 체크포인트를 삭제할 수 없습니다."
                )
            if binding.thread_id in self._active_threads:
                raise SessionBusyError("처리 중인 대화의 체크포인트는 삭제할 수 없습니다.")

            await self.checkpointer.adelete_thread(binding.thread_id)
            self._bindings_by_thread.pop(binding.thread_id, None)
            self._bindings_by_chat.pop(binding.chat_id, None)

    async def binding_for_thread(self, thread_id: str) -> SessionBinding | None:
        """진단과 테스트를 위해 현재 결속을 읽는다."""
        async with self._metadata_lock:
            return self._bindings_by_thread.get(thread_id)


_session_manager = InMemorySessionManager()


def get_session_manager() -> InMemorySessionManager:
    """그래프와 전송 계층이 공유하는 프로세스 전역 세션 관리자를 반환한다."""
    return _session_manager
