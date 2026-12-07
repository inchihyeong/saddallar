"""세션 결속, 직렬화 및 체크포인트 삭제 테스트."""

import asyncio

import pytest

from app.services.sessions import (
    InMemorySessionManager,
    SessionBinding,
    SessionBindingMismatchError,
    SessionBusyError,
)


class FakeCheckpointer:
    def __init__(self) -> None:
        self.deleted_threads: list[str] = []

    async def adelete_thread(self, thread_id: str) -> None:
        self.deleted_threads.append(thread_id)


def binding(**overrides) -> SessionBinding:
    values = {
        "user_id": "user-1",
        "chat_id": "chat-1",
        "thread_id": "thread-1",
        "env": "demo",
    }
    values.update(overrides)
    return SessionBinding(**values)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("user_id", ""),
        ("chat_id", "   "),
        ("thread_id", ""),
        ("env", "prod"),
    ],
)
def test_session_binding_rejects_invalid_values(field, value):
    with pytest.raises(ValueError):
        binding(**{field: value})


async def test_same_binding_can_be_validated_repeatedly():
    manager = InMemorySessionManager()
    session = binding()

    await manager.validate_and_bind(session)
    await manager.validate_and_bind(session)

    assert await manager.binding_for_thread("thread-1") == session


@pytest.mark.parametrize(
    "changed",
    [
        {"user_id": "user-2"},
        {"chat_id": "chat-2"},
        {"env": "real"},
    ],
)
async def test_thread_cannot_be_rebound_to_different_session(changed):
    manager = InMemorySessionManager()
    await manager.validate_and_bind(binding())

    with pytest.raises(SessionBindingMismatchError):
        await manager.validate_and_bind(binding(**changed))


async def test_chat_cannot_be_rebound_to_different_thread():
    manager = InMemorySessionManager()
    await manager.validate_and_bind(binding())

    with pytest.raises(SessionBindingMismatchError):
        await manager.validate_and_bind(binding(thread_id="thread-2"))


async def test_same_thread_rejects_concurrent_execution_without_waiting():
    manager = InMemorySessionManager()

    async with manager.exclusive("thread-1"):
        with pytest.raises(SessionBusyError):
            async with manager.exclusive("thread-1"):
                raise AssertionError("동시 실행은 시작되면 안 됩니다.")


async def test_different_threads_can_execute_concurrently():
    manager = InMemorySessionManager()

    async with manager.exclusive("thread-1"):
        async with manager.exclusive("thread-2"):
            pass


async def test_execution_lock_is_released_after_failure():
    manager = InMemorySessionManager()

    with pytest.raises(RuntimeError, match="실행 실패"):
        async with manager.exclusive("thread-1"):
            raise RuntimeError("실행 실패")

    async with manager.exclusive("thread-1"):
        pass


async def test_delete_removes_checkpoint_and_bidirectional_binding():
    checkpointer = FakeCheckpointer()
    manager = InMemorySessionManager(checkpointer)
    session = binding()
    await manager.validate_and_bind(session)

    await manager.delete(session)

    assert checkpointer.deleted_threads == ["thread-1"]
    assert await manager.binding_for_thread("thread-1") is None
    replacement = binding(user_id="user-2")
    await manager.validate_and_bind(replacement)
    assert await manager.binding_for_thread("thread-1") == replacement


async def test_delete_rejects_mismatched_or_active_session():
    manager = InMemorySessionManager(FakeCheckpointer())
    session = binding()
    await manager.validate_and_bind(session)

    with pytest.raises(SessionBindingMismatchError):
        await manager.delete(binding(user_id="user-2"))

    async with manager.exclusive(session.thread_id):
        with pytest.raises(SessionBusyError):
            await manager.delete(session)


async def test_exclusive_does_not_leave_background_waiters():
    manager = InMemorySessionManager()

    async with manager.exclusive("thread-1"):
        before = len(asyncio.all_tasks())
        with pytest.raises(SessionBusyError):
            async with manager.exclusive("thread-1"):
                pass
        assert len(asyncio.all_tasks()) == before
