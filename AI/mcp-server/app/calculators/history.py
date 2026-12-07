"""기간 시세 집계.

⚠️ **일별 OHLCV 배열을 LLM 에게 내려보내지 않는다.** 100건짜리 배열은 이후
모든 LLM 라운드에 계속 재전송된다. 차트는 프론트가 그리고 프론트는 MCP 를
거치지 않으므로, **LLM 에게 배열이 필요한 순간은 없다.**

`trend` 같은 요약 문자열까지 서버가 만드는 이유도 같다 — 소형 모델이 숫자
30개를 보고 추세를 판단하면 틀린다. 판단을 여기서 끝내고 모델은 문장으로만 옮긴다.
"""

from __future__ import annotations

import statistics
from datetime import date, timedelta
from typing import Any, Literal

Period = Literal["1W", "1M", "3M", "1Y"]

# period → (조회 일수, KIS FID_PERIOD_DIV_CODE)
# 3M 이상은 일봉으로 받으면 100건 상한에 걸리므로 주봉·월봉으로 내린다.
_PERIOD: dict[str, tuple[int, str]] = {
    "1W": (7, "D"),
    "1M": (30, "D"),
    "3M": (90, "W"),
    "1Y": (365, "M"),
}

# 등락률이 이 아래면 "보합". 소형 모델이 0.3% 를 "상승"이라 말하지 않게 한다.
_FLAT_RATE = 1.0
_FLAT_VOLUME = 10.0


def period_range(period: str, today: date) -> tuple[str, str, str]:
    """`period` → (시작일, 종료일, KIS 기간분류코드). 전부 YYYYMMDD."""
    days, code = _PERIOD.get(period, _PERIOD["1M"])
    start = today - timedelta(days=days)
    return start.strftime("%Y%m%d"), today.strftime("%Y%m%d"), code


def _i(raw: dict[str, Any], key: str) -> int:
    try:
        return int(float(raw.get(key) or 0))
    except (TypeError, ValueError):
        return 0


def _label(rate: float, flat: float, up: str, down: str) -> str:
    if rate > flat:
        return up
    if rate < -flat:
        return down
    return "보합"


def summarize(rows: list[dict[str, Any]], period: str) -> dict[str, Any]:
    """KIS `inquire-daily-itemchartprice` 의 output2 → 집계.

    KIS 는 **최신순**으로 준다. 여기서 과거순으로 뒤집어 계산한다.
    """
    # 종가가 0인 행은 휴장일 자리다. 그대로 두면 등락률이 -100% 가 된다.
    rows = [r for r in reversed(rows) if _i(r, "stck_clpr") > 0]
    if not rows:
        return {"period": period, "dataPoints": 0}

    closes = [_i(r, "stck_clpr") for r in rows]
    start_price, end_price = closes[0], closes[-1]
    change = end_price - start_price
    change_rate = round(change / start_price * 100, 2) if start_price else 0.0

    hi = max(rows, key=lambda r: _i(r, "stck_hgpr"))
    lo = min(rows, key=lambda r: _i(r, "stck_lwpr"))

    volumes = [_i(r, "acml_vol") for r in rows]
    avg_volume = round(statistics.fmean(volumes)) if volumes else 0

    # 거래량 추세 — 뒤쪽 절반이 앞쪽 절반보다 늘었는지. 절반씩 갈라 비교하면
    # 하루치 급등락에 흔들리지 않는다.
    half = len(volumes) // 2
    volume_rate = 0.0
    if half:
        early = statistics.fmean(volumes[:half])
        late = statistics.fmean(volumes[half:])
        if early:
            volume_rate = (late - early) / early * 100

    # 변동성 — 일간 등락률의 표준편차. 표본이 2개 미만이면 계산할 수 없다.
    daily = [(b - a) / a * 100 for a, b in zip(closes, closes[1:], strict=False) if a]
    volatility = round(statistics.pstdev(daily), 2) if len(daily) > 1 else 0.0

    return {
        "period": period,
        "from": _fmt(rows[0].get("stck_bsop_date")),
        "to": _fmt(rows[-1].get("stck_bsop_date")),
        "dataPoints": len(rows),
        "startPrice": start_price,
        "endPrice": end_price,
        "change": change,
        "changeRate": change_rate,
        "high": _i(hi, "stck_hgpr"),
        "highDate": _fmt(hi.get("stck_bsop_date")),
        "low": _i(lo, "stck_lwpr"),
        "lowDate": _fmt(lo.get("stck_bsop_date")),
        "avgVolume": avg_volume,
        "volumeTrend": _label(volume_rate, _FLAT_VOLUME, "증가", "감소"),
        "trend": _label(change_rate, _FLAT_RATE, "상승", "하락"),
        "volatility": volatility,
    }


def _fmt(ymd: Any) -> str | None:
    """YYYYMMDD → YYYY-MM-DD. LLM 이 날짜를 다시 조립하지 않게 한다."""
    s = str(ymd or "")
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 else None
