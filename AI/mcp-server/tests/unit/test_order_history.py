"""주문내역 매핑의 불변조건.

KIS `inquire-daily-ccld` 응답을 우리 형태로 옮기는 부분만 다룬다.
순수 함수와 픽스처만 쓰므로 서버가 없어도 돈다.
"""

from app.mocks import load
from app.tools.order import derive_status, to_order

# 🔒 tool 응답에 절대 나가면 안 되는 필드. KIS 가 응답에 실어 보낸다.
PII_FIELDS = ("ctac_tlno", "inqr_ip_addr", "ordr_empno", "ord_gno_brno")


def rows() -> list[dict]:
    return load("inquire_daily_ccld")["output1"]


def by_odno(odno: str) -> dict:
    return next(r for r in rows() if r["odno"] == odno)


# --- 🔒 개인정보 ---------------------------------------------------------


def test_픽스처에_개인정보_필드가_실제로_들어있다() -> None:
    """픽스처가 이 함정을 잃으면 아래 누출 테스트가 아무것도 검증하지 않는다."""
    row = rows()[0]
    for field in PII_FIELDS:
        assert field in row, f"{field} 가 픽스처에서 사라졌다"


def test_tool_응답에_개인정보가_실리지_않는다() -> None:
    """💰 LLM 컨텍스트에 들어가면 그대로 채팅에 노출된다."""
    for row in rows():
        mapped = to_order(row)
        for field in PII_FIELDS:
            assert field not in mapped
        # 값 자체가 다른 키로 새어나가지도 않아야 한다
        leaked = {v for v in mapped.values() if isinstance(v, str)}
        for field in PII_FIELDS:
            assert row.get(field) not in leaked


# --- status 파생 ---------------------------------------------------------


def test_상태_5종이_픽스처에_전부_있다() -> None:
    """하나라도 빠지면 그 분기가 죽어도 모른다."""
    got = {derive_status(r) for r in rows()}
    assert got == {"FILLED", "PARTIAL", "PENDING", "CANCELLED", "REJECTED"}


def test_취소가_부분체결보다_먼저_판정된다() -> None:
    """💰 취소된 주문도 부분체결이 있을 수 있다.

    체결 수량부터 보면 PARTIAL 로 오판한다. 사용자는 살아 있는 주문으로 안다.
    """
    row = by_odno("0016310200")
    assert row["cncl_yn"] == "Y"
    assert 0 < int(row["tot_ccld_qty"]) < int(row["ord_qty"]), "부분체결 상태여야 함정이 성립한다"
    assert derive_status(row) == "CANCELLED"


def test_cncl_yn_은_N_이_아니라_빈_문자열이다() -> None:
    """실측값이다. "N" 을 기대하고 짜면 전부 취소로 판정된다."""
    normal = by_odno("0016292100")
    assert normal["cncl_yn"] == ""
    assert derive_status(normal) != "CANCELLED"


def test_거부는_체결수량보다_먼저_판정된다() -> None:
    row = by_odno("0016320300")
    assert int(row["rjct_qty"]) > 0
    assert derive_status(row) == "REJECTED"


def test_미체결과_부분체결_구분() -> None:
    assert derive_status(by_odno("0016218700")) == "PENDING"  # 3주 주문 / 0주 체결
    assert derive_status(by_odno("0016300100")) == "PARTIAL"  # 3주 주문 / 1주 체결
    assert derive_status(by_odno("0016292100")) == "FILLED"  # 1주 주문 / 1주 체결


# --- 필드 매핑 -----------------------------------------------------------


def test_시장가_주문은_주문가가_null_이다() -> None:
    """💰 KIS 는 시장가의 ord_unpr 을 0 으로 준다.

    그대로 내려보내면 LLM 이 "0원에 주문하셨네요"라고 말한다.
    """
    row = by_odno("0016204300")
    assert row["ord_dvsn_cd"] == "01"
    assert int(row["ord_unpr"]) == 0, "픽스처가 이 함정을 담고 있어야 한다"

    mapped = to_order(row)
    assert mapped["orderType"] == "MARKET"
    assert mapped["orderPrice"] is None
    assert mapped["avgFillPrice"] == 610, "체결 평균가는 남아 있어야 한다"


def test_매도매수_구분() -> None:
    assert to_order(by_odno("0016292100"))["side"] == "SELL"  # 01 현금매도
    assert to_order(by_odno("0016204300"))["side"] == "BUY"  # 02 현금매수


def test_주문시각은_ISO_로_조립된다() -> None:
    """LLM 이 20260907 + 133413 을 직접 조립하지 않게 서버가 끝낸다."""
    mapped = to_order(by_odno("0016292100"))
    assert mapped["orderedAt"] == "2026-09-07T13:34:13+09:00"


def test_원주문번호는_없으면_null() -> None:
    """KIS 는 빈 문자열로 준다. 그대로 두면 LLM 이 빈 값을 주문번호로 읽는다."""
    assert to_order(by_odno("0016292100"))["originalOrderNo"] is None
