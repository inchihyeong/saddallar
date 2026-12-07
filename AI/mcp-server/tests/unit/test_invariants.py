"""반드시 지켜야 하는 것들.

이걸 어기면 실제 돈이 잘못 나간다. 순수 함수만 다루므로 서버가 없어도 돈다.
"""

import pytest

from app.calculators.pricing import (
    fallback_tick_size,
    is_valid_tick,
    round_to_tick,
    worst_fill_price,
)
from app.config import settings
from app.envelope import RETRYABLE, ErrorCode, ToolError, err, ok
from app.guards.trading import check_killswitch, check_limits, check_whitelist
from app.mocks import load
from app.tools.account import to_holding
from app.tools.quote import to_quote

# --- 호가단위 -----------------------------------------------------------


@pytest.mark.parametrize(
    ("price", "tick"),
    [
        (1_999, 1),
        (2_000, 5),  # 경계
        (4_999, 5),
        (5_000, 10),  # 경계
        (19_999, 10),
        (20_000, 50),  # 경계
        (49_999, 50),
        (50_000, 100),  # 경계
        (199_999, 100),
        (200_000, 500),  # 경계
        (253_500, 500),  # 005930 실측값과 일치해야 한다
        (499_999, 500),
        (500_000, 1_000),  # 경계
        (1_000_000, 1_000),
    ],
)
def test_호가단위_경계값(price: int, tick: int) -> None:
    assert fallback_tick_size(price) == tick


def test_호가단위_검증과_보정() -> None:
    assert is_valid_tick(253_500, 500)
    assert not is_valid_tick(253_501, 500)
    assert round_to_tick(253_501, 500) == 253_500


# --- 응답 봉투 ----------------------------------------------------------


def test_봉투는_ok_data_또는_error() -> None:
    assert ok({"a": 1}) == {"ok": True, "data": {"a": 1}}
    e = err(ErrorCode.INVALID_HOLDING)
    assert e["ok"] is False
    assert e["error"]["code"] == "INVALID_HOLDING"
    assert e["error"]["message"]  # 사용자에게 보여줄 한국어가 비어 있으면 안 된다


def test_AUTH_EXPIRED_만_재시도_대상이다() -> None:
    """Java 가 자동 재시도하는 건 이것뿐이다. 주문 경로는 어떤 오류든 재시도 금지."""
    assert ErrorCode.AUTH_EXPIRED in RETRYABLE
    assert err(ErrorCode.AUTH_EXPIRED)["error"]["retryable"] is True
    # 타임아웃은 재시도 대상이 아니다 — 주문이 접수됐는지 알 수 없다
    assert ErrorCode.UPSTREAM_TIMEOUT not in RETRYABLE
    for code in (ErrorCode.INVALID_HOLDING, ErrorCode.INSUFFICIENT_FUNDS):
        assert err(code)["error"]["retryable"] is False


def test_모든_에러코드에_기본_메시지가_있다() -> None:
    for code in ErrorCode:
        assert err(code)["error"]["message"]


# --- 가드 ---------------------------------------------------------------


async def test_킬스위치가_켜지면_주문이_막힌다() -> None:
    """환경변수만으로 막힌다. Redis 를 부르기 전에 걸린다.

    💰 Redis 가 없어도 이 테스트가 통과해야 한다 — 환경변수 킬스위치가
    외부 의존성 없이 동작한다는 뜻이다.
    """
    with pytest.raises(ToolError) as e:
        await check_killswitch()
    assert e.value.code is ErrorCode.TRADING_DISABLED


def test_화이트리스트_외_종목은_거부된다(monkeypatch: pytest.MonkeyPatch) -> None:
    """💰 목록을 테스트가 직접 정한다. `.env` 값에 기대면 로컬 설정이 테스트를 바꾼다."""
    monkeypatch.setattr(settings, "dev_mode", True)
    monkeypatch.setattr(settings, "dev_symbol_whitelist", "005930")

    check_whitelist("005930")  # 통과해야 한다
    with pytest.raises(ToolError) as e:
        check_whitelist("035720")
    assert e.value.code is ErrorCode.SYMBOL_NOT_ALLOWED


def test_빈_화이트리스트는_제한_없음이다(monkeypatch: pytest.MonkeyPatch) -> None:
    """💰 빈 목록을 "아무것도 허용 안 함"으로 읽으면 끄려던 사람이 전 종목을 잠근다.

    전부 막는 건 킬스위치(TRADING_ENABLED=false)의 역할이다. 이 가드는 "개발 중
    특정 종목으로 좁히기"가 목적이고, 좁히지 않는 상태가 기본이어야 한다.
    """
    monkeypatch.setattr(settings, "dev_symbol_whitelist", "")
    check_whitelist("035720")  # 아무 종목이나 통과한다


def test_수량_금액_상한(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "dev_mode", True)  # .env 가 false 여도 가드를 검증한다
    monkeypatch.setattr(settings, "dev_max_qty", 1)
    monkeypatch.setattr(settings, "dev_max_amount", 10_000)

    check_limits(1, 9_999)
    with pytest.raises(ToolError) as e:
        check_limits(2, 9_999)
    assert e.value.code is ErrorCode.LIMIT_EXCEEDED
    with pytest.raises(ToolError):
        check_limits(1, 10_001)


def test_시장가는_상한가_기준으로_상한을_넘는다(monkeypatch: pytest.MonkeyPatch) -> None:
    """💰 현재가로 검증하면 급등 시 상한을 넘는 주문이 통과한다.

    현재가 253,500 / 상한가 325,500 인 종목을 상한 300,000원 계좌에서 살 때,
    현재가 기준이면 통과하지만 상한가 기준이면 막혀야 한다.
    """
    monkeypatch.setattr(settings, "dev_mode", True)
    monkeypatch.setattr(settings, "dev_max_qty", 10)
    monkeypatch.setattr(settings, "dev_max_amount", 300_000)

    check_limits(1, 253_500)  # 현재가 기준이라면 통과
    with pytest.raises(ToolError):
        check_limits(1, 325_500)  # 상한가 기준이면 막힌다 — 이게 맞는 동작


def test_최악의_체결가는_매수와_매도가_반대다() -> None:
    """💰 매도에 상한가를 쓰면 받을 금액을 실제보다 크게 알려 준다.

    상한가는 매도자에게 **최선**이다. 양쪽에 상한가를 쓰면 승인안의
    worstCaseAmount("최소 이만큼 받는다") 자리에 최대치가 들어간다.
    """
    q = to_quote(load("inquire_price_005930")["output"], "005930")
    assert q["lowerLimit"] < q["upperLimit"], "픽스처가 둘을 같게 만들면 이 불변조건을 못 지킨다"

    assert worst_fill_price("BUY", q["upperLimit"], q["lowerLimit"]) == q["upperLimit"]
    assert worst_fill_price("SELL", q["upperLimit"], q["lowerLimit"]) == q["lowerLimit"]


# --- KIS 응답 매핑 ------------------------------------------------------


def test_보유수량과_매도가능수량은_다를_수_있다() -> None:
    """매도 판단은 hldg_qty 가 아니라 ord_psbl_qty 기준이다."""
    row = (load("inquire_balance")["output1"])[0]
    h = to_holding(row)
    assert h["qty"] == 10
    assert h["sellableQty"] == 8
    assert h["sellableQty"] < h["qty"], "픽스처가 둘을 같게 만들면 이 불변조건을 못 지킨다"


def test_시세_매핑() -> None:
    out = load("inquire_price_005930")["output"]
    q = to_quote(out, "005930")

    assert q["name"] == "삼성전자", "시세 응답에는 종목명이 없다. 마스터 조인이 필요하다"
    assert q["price"] == 253_500
    assert q["tickSize"] == 500, "호가단위는 KIS 응답(aspr_unit)에서 온다"
    assert q["lowerLimit"] < q["price"] < q["upperLimit"]
    assert q["isHalted"] is False


def test_거래정지_판정() -> None:
    """임시정지·정리매매만 거래정지다."""
    out = load("inquire_price_005930")["output"]

    assert to_quote({**out, "temp_stop_yn": "Y"}, "005930")["isHalted"]
    assert to_quote({**out, "sltr_yn": "Y"}, "005930")["isHalted"]


def test_관리종목은_거래정지가_아니다() -> None:
    """💰 관리종목은 거래된다. 거래정지로 합치면 실제 보유 종목을 팔 수 없다.

    2026-09-11 실측 — CMG제약(058820)이 mang_issu_cls_code='Y' 인데 이 계좌가
    09-07 에 사고 팔아 둘 다 체결됐다. 이 테스트는 원래 반대로(관리종목→정지)
    단정하고 있었고, 실연동 첫날 create_order_draft 가 TRADING_HALTED 를 내면서
    드러났다. **isAdminIssue 로 따로 내려가고 드래프트가 경고를 붙인다.**
    """
    out = load("inquire_price_005930")["output"]
    q = to_quote({**out, "mang_issu_cls_code": "Y"}, "005930")

    assert q["isHalted"] is False
    assert q["isAdminIssue"] is True


def test_매수가능수량은_미수없는수량이다() -> None:
    """💰 max_buy_qty 는 대용·재사용금액을 포함해 빚내서 사는 수량이 섞인다."""
    out = load("inquire_psbl_order_005930")["output"]
    assert int(out["nrcvb_buy_qty"]) < int(out["max_buy_qty"]), (
        "픽스처가 둘을 같게 만들면 잘못된 필드를 써도 테스트가 통과한다"
    )
