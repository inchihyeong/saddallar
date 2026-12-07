"""장 운영시간 판정.

**tool 로 노출하지 않는다.** "오늘 장 열려?"는 사용자가 잘 묻지 않는 질문이고,
서버가 알아서 판단해야 할 값이다. LLM 에게 고르게 하면 후보만 늘어난다.

이걸 넣는 진짜 이유는 개발 편의다. 개발 시간 대부분이 장 마감 후라, 이게 없으면
KIS 가 주는 실패를 **"버그인지 장 마감인지" 구분할 수 없다.**

    ❌ "일시적인 오류가 발생했습니다"        ← 모델이 얼버무린다
    ✅ "오늘은 휴장일이라 조회할 수 없어요"   ← 정확

판정(`is_market_open`·`market_is_open`)과 차단(`check_market_open`)을 나눠 둔다. 실연동에서만
도는 경로를 테스트로 덮으려면 판정이 순수 함수여야 한다.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING, Any

from app.config import settings
from app.envelope import ErrorCode, ToolError

if TYPE_CHECKING:
    from app.clients.kis import KisClient

KST = timezone(timedelta(hours=9))

# 정규장 09:00 ~ 15:30 KST. 시간외 거래는 MVP 범위 밖이다.
MARKET_OPEN = time(9, 0)
MARKET_CLOSE = time(15, 30)

# 날짜 키 캐시. 휴장일 표는 하루 한 번만 바뀌므로 tool 마다 KIS 를 부르면
# 호출 수만 늘어난다. 프로세스가 살아 있는 동안 하루 1회로 끝난다.
#
# ⚠️ **캐시하는 건 "그날이 개장일인가"이지 "지금 열려 있는가"가 아니다.**
# 후자를 캐시하면 장중에 채운 값이 마감 후에도 "열림"으로 남는다.
_open_day_cache: dict[str, bool] = {}


def is_open_day(rows: list[dict[str, Any]], day: date) -> bool | None:
    """휴장일 표에서 그날의 개장 여부를 찾는다. 표에 없으면 None.

    💰 **`opnd_yn`(개장일여부)을 쓴다. `tr_day_yn`(거래일여부)이 아니다.**
    실측에서 토요일의 `tr_day_yn` 이 `Y` 로 나왔다 — "거래일"은 우리가 생각하는
    장 개장일과 다른 개념이다. 이름만 보고 고르면 주말에 장이 열려 있다고 판단한다.
    """
    key = day.strftime("%Y%m%d")
    for row in rows:
        if row.get("bass_dt") == key:
            return row.get("opnd_yn") == "Y"
    return None


def is_market_open(rows: list[dict[str, Any]], now: datetime) -> bool:
    """지금 정규장이 열려 있는가.

    표에 그날이 없으면 **주말만 걸러내고 열린 것으로 본다.** 표는 보통 며칠치만
    오므로, 모르는 날짜를 닫힌 것으로 처리하면 멀쩡한 평일 요청이 막힌다.
    """
    now = now.astimezone(KST)
    open_day = is_open_day(rows, now.date())
    if open_day is None:
        open_day = now.weekday() < 5  # 월~금
    return open_day and MARKET_OPEN <= now.time() <= MARKET_CLOSE


async def market_is_open(client: KisClient) -> bool:
    """지금 정규장 안인지. 휴장일은 KIS `chk-holiday` 로 확인하고 날짜별로 캐시한다.

    조회 tool 이 이 값을 응답에 `marketOpen` 으로 싣는다. 장이 닫혀도 KIS 는 종가를 주므로
    조회는 막지 않는다 — 사용자는 "얼마야"에 종가라도 들어야 한다 (2026-09-21 결정).
    """
    if settings.mcp_mode == "mock":
        # Mock 에서는 강제하지 않는다. 개발 시간 대부분이 장 마감 후라
        # 켜 두면 주문 tool 이 막혀 Mock 의 존재 이유가 사라진다.
        return not settings.mock_market_closed

    now = datetime.now(KST)
    key = now.strftime("%Y%m%d")
    if key not in _open_day_cache:
        res = await client.chk_holiday(key)
        open_day = is_open_day(res.get("output") or [], now.date())
        _open_day_cache.clear()  # 날짜가 바뀌면 옛 항목은 필요 없다
        _open_day_cache[key] = now.weekday() < 5 if open_day is None else open_day

    return bool(_open_day_cache[key] and MARKET_OPEN <= now.time() <= MARKET_CLOSE)


async def check_market_open(client: KisClient) -> None:
    """장이 닫혀 있으면 `MARKET_CLOSED`. **주문 경로(`create_order_draft`)에만 건다.**

    시세·지수·순위 조회는 2026-09-21 부터 막지 않는다 — KIS 가 마감 후에도 종가를 주고,
    증권 앱들도 다 보여준다. 대신 응답의 `marketOpen: false` 로 "종가 기준"임을 알린다.
    과거 시세·투자의견·계좌·주문내역은 원래부터 걸지 않았다.
    """
    if not await market_is_open(client):
        raise ToolError(ErrorCode.MARKET_CLOSED)
