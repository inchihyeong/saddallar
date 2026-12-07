"""테스트 전역 가드.

💰 **자동화 테스트는 Mock 전용이다.** 테스트 러너는 반복 실행이 기본이라,
실계좌에 붙으면 실행 횟수만큼 주문이 나간다.
"""

import pytest

from app import runtime
from app.config import settings

# 💰 pytest-asyncio 가 루프를 만들기 전에 정책을 고정한다. conftest 는 수집
# 직전에 import 되므로 여기가 테스트 쪽 "진입점"이다. (→ app/runtime.py)
runtime.configure()


@pytest.fixture(autouse=True)
def force_mock_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """어떤 테스트도 실전 경로를 타지 못하게 한다."""
    monkeypatch.setattr(settings, "mcp_mode", "mock")
    monkeypatch.setattr(settings, "trading_enabled", False)


@pytest.fixture
def trading_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """주문 검증을 테스트할 때만 킬스위치를 연다. Mock 모드는 유지된다."""
    monkeypatch.setattr(settings, "trading_enabled", True)
