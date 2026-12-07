"""매수가능조회가 ORD_DVSN 에 따라 어떻게 달라지는지 확인한다. 조회만 한다.

    uv run python scripts/probe_psbl_ord_dvsn.py

💰 확인하려는 것 — **시장가(`01`)일 때 KIS 가 어느 단가로 수량을 계산하는가.**
응답 `psbl_qty_calc_unpr` 에 KIS 가 쓴 단가가 온다. 현재가면 우리 Mock 과 같고,
상한가면 실연동이 Mock 보다 적은 수량을 준다.

`create_order_draft` 가 이 답(`nrcvb_buy_qty`)을 그대로 차단선으로 쓴다.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from scripts.kis_smoke import (  # noqa: E402
    QUOTATIONS,
    TR_PRICE,
    TR_PSBL_ORDER,
    TRADING,
    _request,
    auth_headers,
    get_token,
)

SYMBOL = "005930"
FIELDS = ("psbl_qty_calc_unpr", "nrcvb_buy_qty", "max_buy_qty", "ord_psbl_cash")


def _psbl(token: str, price: int, ord_dvsn: str) -> dict[str, str]:
    res = _request(
        "GET",
        f"{TRADING}/inquire-psbl-order",
        params={
            "CANO": settings.kis_cano,
            "ACNT_PRDT_CD": settings.kis_acnt_prdt_cd,
            "PDNO": SYMBOL,
            "ORD_UNPR": str(price),
            "ORD_DVSN": ord_dvsn,
            "CMA_EVLU_AMT_ICLD_YN": "N",
            "OVRS_ICLD_YN": "N",
        },
        headers=auth_headers(token, TR_PSBL_ORDER),
    )
    if res.get("rt_cd") != "0":
        print(
            f"  ⚠️ rt_cd={res.get('rt_cd')} msg_cd={res.get('msg_cd')} "
            f"{res.get('msg1', '').strip()}"
        )
    return res.get("output") or {}


def main() -> int:
    if not settings.kis_cano:
        print("KIS_CANO 가 비어 있다.")
        return 1

    token = get_token()

    quote = _request(
        "GET",
        f"{QUOTATIONS}/inquire-price",
        params={"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": SYMBOL},
        headers=auth_headers(token, TR_PRICE),
    ).get("output") or {}
    price = int(quote.get("stck_prpr") or 0)
    upper = int(quote.get("stck_mxpr") or 0)
    lower = int(quote.get("stck_llam") or 0)
    print(f"\n{SYMBOL}  현재가 {price:,}  상한가 {upper:,}  하한가 {lower:,}")

    print(f"\n{'ORD_DVSN':<18}" + "".join(f"{f:>20}" for f in FIELDS))
    print("-" * (18 + 20 * len(FIELDS)))
    rows = {}
    for label, dvsn in (("00 지정가", "00"), ("01 시장가", "01")):
        out = _psbl(token, price, dvsn)
        rows[dvsn] = out
        print(f"{label:<18}" + "".join(f"{out.get(f, '-'):>20}" for f in FIELDS))

    # 💰 결론 — KIS 가 시장가를 어느 단가로 계산했나
    used = rows.get("01", {}).get("psbl_qty_calc_unpr")
    print()
    if not used:
        print("판정 불가 — 시장가 응답에 psbl_qty_calc_unpr 이 없다.")
    elif int(float(used)) == upper:
        print(f"→ 시장가는 **상한가({upper:,})** 로 계산한다. Mock(현재가 기준)이 더 관대하다.")
    elif int(float(used)) == price:
        print(f"→ 시장가도 **현재가({price:,})** 로 계산한다. Mock 과 같다.")
    else:
        print(f"→ 제3의 단가 {int(float(used)):,} 로 계산한다. 현재가·상한가 둘 다 아니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
