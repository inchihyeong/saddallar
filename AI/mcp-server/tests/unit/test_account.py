"""계좌 tool 매핑의 불변조건.

KIS `inquire-balance` 응답을 잔고 요약·포트폴리오로 옮기는 부분만 다룬다.
순수 함수와 픽스처만 쓰므로 서버가 없어도 돈다.

💰 BE 가 같은 API 로 마이페이지를 만들며 실계좌로 검산하다 찾은 버그 둘을 못 박는다
(2026-09-16). 픽스처는 헷갈리기 쉬운 값을 일부러 다르게 둔다 — 같게 두면 잘못된
필드를 읽어도 통과한다.
"""

import pytest

from app.mocks import load
from app.tools.account import to_balance, to_portfolio


@pytest.fixture
def balance() -> dict:
    return load("inquire_balance")


@pytest.fixture
def summary(balance: dict) -> dict:
    return balance["output2"][0]


# --- 픽스처 함정 ---------------------------------------------------------


def test_픽스처는_예수금과_D2를_다르게_둔다(summary: dict) -> None:
    """당일 매수 대금(thdt_buy_amt)만큼 예수금이 D+2 보다 크다. 이 차이가 아래 테스트의 근거다."""
    dnca = int(summary["dnca_tot_amt"])
    d2 = int(summary["prvs_rcdl_excc_amt"])
    assert dnca > d2, "픽스처가 둘을 같게 만들면 cash 가 어느 필드인지 검증할 수 없다"
    assert dnca - d2 == int(summary["thdt_buy_amt"])


def test_픽스처_총자산은_D2와_주식평가의_합이다(summary: dict) -> None:
    """실측(2026-09-16) — tot_evlu_amt 는 dnca 가 아니라 D+2 에 주식 평가를 더한 값이다."""
    d2 = int(summary["prvs_rcdl_excc_amt"])
    assert int(summary["tot_evlu_amt"]) == d2 + int(summary["scts_evlu_amt"])


# --- 현금은 D+2 ---------------------------------------------------------


def test_cash는_D2_정산예수금이다(summary: dict) -> None:
    """💰 dnca 를 쓰면 오늘 산 종목 대금이 현금에도 주식에도 들어가 총자산과 어긋난다."""
    b = to_balance(summary)
    assert b["cash"] == 323_000
    assert b["cash"] == b["settlementD2"]
    assert b["deposit"] == 830_000, "예수금은 한투 앱 표기와 맞추기 위해 따로 내려준다"
    assert b["cash"] != b["deposit"]


def test_현금과_주식평가의_합이_총자산이다(balance: dict, summary: dict) -> None:
    p = to_portfolio(balance["output1"], summary)
    stock_eval = sum(pos["evalAmount"] for pos in p["positions"])
    assert p["cash"] + stock_eval == p["totalEvalAmount"]


def test_현금비중과_종목비중의_합은_100이다(balance: dict, summary: dict) -> None:
    """도넛의 근거. dnca 로 계산하면 BE 실측처럼 103.9 가 나온다."""
    p = to_portfolio(balance["output1"], summary)
    total = p["cashRatio"] + sum(pos["weight"] for pos in p["positions"])
    assert total == pytest.approx(100.0, abs=0.02)


def test_dnca로_계산하면_비중_합이_100을_넘는다(balance: dict, summary: dict) -> None:
    """이 테스트가 깨지면 픽스처가 함정을 잃은 것이다 — 위 테스트가 아무것도 검증하지 않게 된다."""
    wrong = {**summary, "prvs_rcdl_excc_amt": summary["dnca_tot_amt"]}
    p = to_portfolio(balance["output1"], wrong)
    assert p["cashRatio"] + sum(pos["weight"] for pos in p["positions"]) > 100.0


# --- 수익률은 손익 ÷ 매입 -----------------------------------------------


def test_총수익률은_손익_나누기_매입금액이다(balance: dict, summary: dict) -> None:
    """💰 asst_icdc_erng_rt 는 전일 대비 자산증감률이다. 손익 −4 에 0.00 이 왔다(실측)."""
    p = to_portfolio(balance["output1"], summary)
    assert p["totalProfitLossRate"] == pytest.approx(135_000 / 2_400_000 * 100, abs=0.01)
    kis_rate = float(summary["asst_icdc_erng_rt"])
    assert p["totalProfitLossRate"] != pytest.approx(kis_rate, abs=0.01), (
        "픽스처의 asst_icdc_erng_rt 가 손익÷매입 과 같으면 어느 쪽을 읽는지 검증할 수 없다"
    )


def test_총수익률_정의는_종목별_수익률과_같다(balance: dict, summary: dict) -> None:
    """종목이 하나뿐인 픽스처라 총수익률 == 그 종목의 evlu_pfls_rt 여야 한다."""
    p = to_portfolio(balance["output1"], summary)
    assert p["positionCount"] == 1
    assert p["totalProfitLossRate"] == pytest.approx(p["positions"][0]["profitLossRate"], abs=0.01)


# --- 빈 계좌 -------------------------------------------------------------


def test_빈_계좌는_0으로_나누지_않는다() -> None:
    p = to_portfolio([], {})
    assert p["cashRatio"] == 0.0
    assert p["totalProfitLossRate"] == 0.0
    assert p["topGainer"] is None
    assert p["positionCount"] == 0
