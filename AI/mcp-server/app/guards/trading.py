"""거래 안전장치.

**개발 단계부터 실전계좌를 쓴다. 버그가 곧 금전 손실이다.**

안전장치를 한곳에 모은다 — tool마다 흩어지면 킬스위치가 새는 경로가 생긴다.
검증 체인에서 **가드가 도메인 검증보다 먼저** 평가된다.

    ① 킬스위치   ② 화이트리스트   ③ 수량·금액 상한   ④ 일일 건수

> 킬스위치는 **Java도 실행 직전에 다시 확인해야 한다.** 드래프트에서만 검사하면
> 이미 발급된 승인 건이 킬스위치를 통과한다.
"""

from app.clients import token_store
from app.config import settings
from app.envelope import ErrorCode, ToolError


async def check_killswitch() -> None:
    """① 전체 주문 차단.

    두 곳을 본다. **어느 한쪽이라도 막으면 막힌다.**

        환경변수 TRADING_ENABLED=false   → 차단
        Redis    trading:enabled="false" → 차단 (배포 없이 끌 수 있다)

    💰 **Redis 는 끄는 것만 가능하다.** 키가 없거나 Redis 가 죽어 있으면
    환경변수를 따른다. Redis 에 무엇을 써도 가드가 **열리지는** 않는다 —
    사고 시 `redis-cli SET trading:enabled false` 로 멈추는 게 목적이지,
    Redis 가 가드를 켜는 권한을 갖는 게 아니다.
    """
    if not settings.trading_enabled:
        raise ToolError(ErrorCode.TRADING_DISABLED)
    if await token_store.is_trading_killed():
        raise ToolError(ErrorCode.TRADING_DISABLED)


def check_whitelist(symbol: str) -> None:
    """② 개발 중에는 지정 종목만 허용한다.

    💰 **비어 있으면 제한 없음**이다. "빈 목록 = 아무것도 허용 안 함"으로 두면
    `DEV_SYMBOL_WHITELIST=` 로 껐을 때 전 종목이 `SYMBOL_NOT_ALLOWED` 로 막히는데,
    끄려던 사람의 의도와 정반대다. 목록 전체를 잠그려면 `TRADING_ENABLED=false`
    (킬스위치)를 쓴다 — 그게 "전부 막기"의 정식 수단이다.
    """
    if not settings.dev_mode:
        return
    if not settings.whitelist:
        return
    if symbol not in settings.whitelist:
        raise ToolError(
            ErrorCode.SYMBOL_NOT_ALLOWED,
            "개발 중에는 지정된 종목만 주문할 수 있습니다.",
        )


def check_limits(qty: int, worst_case_amount: int) -> None:
    """③ 수량·금액 상한.

    💰 `worst_case_amount` 는 **최악의 체결가 기준**이어야 한다. 시장가를
    현재가로 검증하면 체결 시점에 급등한 경우 상한을 넘는 주문이 통과한다.
    """
    if not settings.dev_mode:
        return

    if qty > settings.dev_max_qty:
        raise ToolError(
            ErrorCode.LIMIT_EXCEEDED,
            f"개발 중에는 한 번에 {settings.dev_max_qty}주까지만 주문할 수 있습니다.",
        )
    if worst_case_amount > settings.dev_max_amount:
        raise ToolError(
            ErrorCode.LIMIT_EXCEEDED,
            f"개발 중에는 {settings.dev_max_amount:,}원까지만 주문할 수 있습니다. "
            f"(이 주문의 최대 금액 {worst_case_amount:,}원)",
        )


# 가드는 개별로 부른다. 묶어서 한 번에 부르면 호출 위치가 하나로 고정되는데,
# 킬스위치·화이트리스트는 KIS 호출 전에, 개발 상한은 금액이 계산된 뒤에 평가해야 한다.
# TODO(D+5): ④ 일일 건수 상한. 드래프트가 아니라 실제 실행 건수를 세야 하므로
# Java 쪽이 더 정확하다. 담당 협의 필요.
