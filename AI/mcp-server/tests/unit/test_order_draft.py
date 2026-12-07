"""승인안(`create_order_draft`)이 내려보내는 숫자.

Mock 클라이언트로 tool 본문을 그대로 돌린다. 서버·DB·Redis 없이 돈다 —
헤더 컨텍스트만 가짜로 넣는다.

💰 **여기 숫자가 사용자 화면에 그대로 뜬다.** LLM 이 다시 계산하지 않기로 한
값이라, 틀려도 어디서도 걸러지지 않는다.
"""

from typing import Any
from unittest.mock import patch

import pytest

from app.clients.kis import ORD_DVSN_LIMIT, ORD_DVSN_MARKET, MockKisClient
from app.config import settings
from app.mocks import load
from app.tools.order import create_order_draft
from app.tools.quote import to_quote


class _Ctx:
    """`extract_context` 가 보는 건 헤더뿐이다."""

    headers = {"x-user-id": "1", "x-env": "real", "x-trace-id": "test"}


@pytest.fixture
def 주문_가능(monkeypatch: pytest.MonkeyPatch) -> None:
    """💰 가드 값은 테스트가 직접 정한다. `.env` 를 바꾸면 깨지는 테스트를 만들지 않는다."""
    monkeypatch.setattr(settings, "trading_enabled", True)
    monkeypatch.setattr(settings, "dev_mode", False)  # 상한은 test_invariants 가 본다
    monkeypatch.setattr(settings, "allow_market_order", True)


def _limits() -> tuple[int, int]:
    q = to_quote(load("inquire_price_005930")["output"], "005930")
    assert q["lowerLimit"] < q["price"] < q["upperLimit"]
    return q["upperLimit"], q["lowerLimit"]


async def _draft(**kwargs: Any) -> dict[str, Any]:
    res = await create_order_draft(ctx=_Ctx(), **kwargs)  # type: ignore[arg-type]
    assert res["ok"] is True, res
    return res["data"]


@pytest.mark.usefixtures("주문_가능")
async def test_시장가_매도의_worstCaseAmount_는_하한가_기준이다() -> None:
    """💰 상한가는 매도자에게 **최선**이다.

    승인안의 worstCaseAmount 는 "최소 이만큼 받는다"로 표시된다. 여기에
    상한가를 쓰면 받을 금액을 실제보다 크게 알려 주게 된다.
    """
    _, lower = _limits()
    data = await _draft(symbol="005930", side="SELL", qty=2, order_type="MARKET")

    assert data["isEstimate"] is True
    assert data["worstCaseAmount"] == lower * 2
    assert data["worstCaseAmount"] < data["estimatedAmount"], "받는 쪽의 최악은 추정치보다 작다"


@pytest.mark.usefixtures("주문_가능")
async def test_시장가_매수의_worstCaseAmount_는_상한가_기준이다() -> None:
    """매수는 반대다 — 제일 비싸게 사는 경우가 최악이다."""
    upper, _ = _limits()
    data = await _draft(symbol="005930", side="BUY", qty=1, order_type="MARKET")

    assert data["worstCaseAmount"] == upper
    assert data["worstCaseAmount"] > data["estimatedAmount"]


async def test_Mock_도_시장가를_상한가로_계산한다() -> None:
    """💰 KIS 는 시장가 증거금을 상한가로 잡는다 (실계좌 실측 2026-09-23).

    현재가 285,000 종목에 그 단가를 넣어도 ORD_DVSN="01" 이면
    psbl_qty_calc_unpr 이 상한가 359,000 으로 돌아왔다. Mock 이 넘긴 단가로
    계산하면 실연동보다 관대해져, **Mock 에서 통과한 주문이 실연동에서 거절된다.**
    """
    upper, _ = _limits()
    client = MockKisClient()

    limit = (await client.inquire_psbl_order("005930", 253_500, ORD_DVSN_LIMIT))["output"]
    market = (await client.inquire_psbl_order("005930", 253_500, ORD_DVSN_MARKET))["output"]

    assert int(limit["psbl_qty_calc_unpr"]) == 253_500, "지정가는 넘긴 단가를 쓴다"
    assert int(market["psbl_qty_calc_unpr"]) == upper, "시장가는 넘긴 단가를 무시하고 상한가"
    assert int(market["nrcvb_buy_qty"]) < int(limit["nrcvb_buy_qty"])


@pytest.mark.usefixtures("주문_가능")
async def test_KIS_가_준_매수가능수량을_넘으면_거절한다() -> None:
    """차단선은 우리 나눗셈이 아니라 KIS 의 nrcvb_buy_qty 다."""
    res = await create_order_draft(  # type: ignore[arg-type]
        ctx=_Ctx(), symbol="005930", side="BUY", qty=2, order_type="MARKET"
    )

    assert res["ok"] is False
    assert res["error"]["code"] == "INSUFFICIENT_FUNDS"
    assert "1주까지 가능" in res["error"]["message"], "KIS 가 준 수량을 그대로 알려야 한다"


@pytest.mark.usefixtures("주문_가능")
async def test_매수가능조회는_주문유형에_맞는_ORD_DVSN_으로_묻는다() -> None:
    """💰 시장가인데 지정가로 물으면 다른 질문의 답이 온다.

    2026-09-23 까지 "00" 고정이었다. 증거금률·대용은 종목·계좌마다 달라서
    현금 ÷ 단가로는 맞출 수 없으니, 판단을 KIS 에 넘긴다.
    """
    seen: list[str] = []
    real = MockKisClient.inquire_psbl_order

    async def spy(
        self: MockKisClient, symbol: str, price: int, ord_dvsn: str = ORD_DVSN_LIMIT
    ) -> dict[str, Any]:
        seen.append(ord_dvsn)
        return await real(self, symbol, price, ord_dvsn)

    with patch.object(MockKisClient, "inquire_psbl_order", spy):
        await _draft(symbol="005930", side="BUY", qty=1, order_type="MARKET")
        await _draft(symbol="005930", side="BUY", qty=1, order_type="LIMIT", price=253_500)

    assert seen == [ORD_DVSN_MARKET, ORD_DVSN_LIMIT]


@pytest.mark.usefixtures("주문_가능")
async def test_지정가는_worstCaseAmount_를_내려보내지_않는다() -> None:
    """금액이 확정되므로 최악의 경우가 없다. isEstimate 도 false 다."""
    data = await _draft(symbol="005930", side="SELL", qty=1, order_type="LIMIT", price=253_500)

    assert data["isEstimate"] is False
    assert data["worstCaseAmount"] is None
    assert data["referencePrice"] is None
    assert data["estimatedAmount"] == 253_500
