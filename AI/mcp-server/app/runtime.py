"""이벤트 루프 준비.

**진입점에서 가장 먼저 `configure()` 를 부른다.** 루프가 만들어진 뒤에 부르면
아무 효과가 없다 — 정책은 "다음에 만들 루프"에만 적용된다.

지금 막는 건 하나다. Windows 의 기본 루프(`ProactorEventLoop`)에서 psycopg 의
비동기 커넥션이 **연결을 시도하기도 전에** 거부된다.

    InterfaceError: Psycopg cannot use the 'ProactorEventLoop' to run in async mode

설정 문제가 아니다. 같은 URL·같은 자격증명으로 **동기 커넥션은 붙는다.**
psycopg 쪽 제약이라 우회로가 없어서, 루프를 `SelectorEventLoop` 로 바꾼다.

잃는 건 없다. Proactor 가 필요한 건 asyncio 서브프로세스인데 이 서버는 쓰지
않는다. 운영은 리눅스(도커)라 이 분기 자체를 타지 않는다 — 리눅스 기본 루프가
이미 Selector 다. **즉 이 함수는 로컬 개발 전용이다.**
"""

from __future__ import annotations

import asyncio
import sys
import warnings


def configure() -> None:
    """루프 정책을 고정한다. 여러 번 불러도 안전하다."""
    if sys.platform != "win32":
        return

    # ⏳ 정책 API 는 3.14 에서 deprecated 이고 **3.16 에서 사라진다.**
    # 대체 수단은 `asyncio.Runner(loop_factory=...)` 인데, 루프를 만드는 쪽이
    # 우리가 아니라 uvicorn·pytest-asyncio 라서 지금은 쓸 수 없다.
    #
    # 경고를 여기서 삼키는 건 **이 한 줄에 대해서만**이다. 새 경고를 가리지
    # 않도록 범위를 좁혀 둔다. 3.16 으로 올릴 때 이 파일이 깨지면 정상이다 —
    # 그때는 루프 생성 지점을 우리가 쥐는 쪽으로 옮겨야 한다.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
