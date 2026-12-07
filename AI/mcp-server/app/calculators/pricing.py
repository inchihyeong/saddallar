"""가격 계산.

**호가단위의 1차 소스는 KIS 응답의 `aspr_unit` 이다.** 아래 표는 그 값이 없거나
이상할 때만 쓰는 fallback 이다. 종목·시장·제도 변경에 자동으로 따라가려면
응답값을 쓰는 게 맞다.

표는 2023-01-25 KRX 개정 기준이며, 005930(253,500원 → 500원) 실측과 일치했다.
"""

from __future__ import annotations

from typing import Literal

# (미만 가격, 호가단위). 위에서부터 처음 걸리는 구간을 쓴다.
_TICK_TABLE: tuple[tuple[int, int], ...] = (
    (2_000, 1),
    (5_000, 5),
    (20_000, 10),
    (50_000, 50),
    (200_000, 100),
    (500_000, 500),
)
_TICK_ABOVE = 1_000


def fallback_tick_size(price: int) -> int:
    """KIS `aspr_unit` 을 못 쓸 때의 호가단위."""
    for limit, tick in _TICK_TABLE:
        if price < limit:
            return tick
    return _TICK_ABOVE


def is_valid_tick(price: int, tick: int) -> bool:
    return tick > 0 and price % tick == 0


def round_to_tick(price: int, tick: int) -> int:
    """가장 가까운 유효 호가로 내림한다. 안내 메시지용."""
    if tick <= 0:
        return price
    return (price // tick) * tick


def worst_fill_price(side: Literal["BUY", "SELL"], upper_limit: int, lower_limit: int) -> int:
    """시장가에서 사용자에게 가장 불리한 체결가.

    💰 어느 쪽이 불리한지는 side 로 갈린다 — **매수는 제일 비싸게 사는 상한가,
    매도는 제일 싸게 파는 하한가**다. 상한가는 매도자에게 최선의 경우라,
    양쪽에 상한가를 쓰면 승인안의 `worstCaseAmount`("최소 이만큼 받는다")
    자리에 최대치가 들어가 받을 금액을 실제보다 크게 알려 준다.
    """
    return upper_limit if side == "BUY" else lower_limit
