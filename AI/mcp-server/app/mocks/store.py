"""Mock 응답 저장소.

`MCP_MODE=mock` 일 때 KIS 호출 대신 `app/mocks/data/*.json` 을 읽는다.
**바꿔치기는 KIS 호출 지점 한 군데뿐이고, 그 위의 변환·검증 로직은 실연동과
동일하게 동작한다.**

`tests/fixtures/kis/` 는 `scripts/kis_smoke.py` 가 받아온 KIS 응답 원본이고,
여기 `data/` 는 그것을 손질한 Mock 재료다. 실계좌가 비어 있어 보유 종목·주문
내역은 손으로 채워야 하므로 둘을 분리한다.

🔒 **원본 쪽은 gitignore 대상이다.** 연속조회 컨텍스트(`ctx_area_fk100`)처럼
계좌번호가 다른 값에 섞여 오는 필드가 있어 마스킹에서 놓치기 쉽다.
**커밋되는 건 사람이 확인한 이 `data/` 뿐이다.** 원본을 여기로 복사할 때는
계좌 관련 필드가 없는지 보고 옮긴다.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).parent / "data"


@cache
def _read(name: str) -> str:
    path = DATA_DIR / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"Mock 픽스처가 없다: {path}")
    return path.read_text(encoding="utf-8")


def load(name: str) -> dict[str, Any]:
    """픽스처를 읽어 **매번 새 객체로** 돌려준다.

    호출부가 응답을 손대도 캐시가 오염되지 않도록 문자열만 캐시하고
    파싱은 매번 한다.
    """
    # 반환형을 명시해 둔다. Any 로 두면 이 값을 그대로 돌려주는 KIS 클라이언트
    # 메서드가 전부 no-any-return 으로 잡힌다.
    data: dict[str, Any] = json.loads(_read(name))
    return data
