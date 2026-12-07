"""v1.2 시장 tool 의 불변조건.

순수 함수와 픽스처만 다룬다. 서버가 없어도 돈다.
"""

from datetime import date, datetime

import pytest

from app.calculators.history import period_range, summarize
from app.guards.market import KST, is_market_open, is_open_day
from app.mocks import load
from app.tools.market import normalize_opinion

# --- 휴장일 판정 --------------------------------------------------------


def _holiday_rows() -> list[dict]:
    return load("chk_holiday")["output"]


def test_개장일은_tr_day_yn_이_아니라_opnd_yn_으로_본다() -> None:
    """💰 실측에서 토요일의 tr_day_yn 이 Y 로 나왔다.

    "거래일"은 장 개장일과 다른 개념이다. 이름만 보고 tr_day_yn 을 고르면
    주말에 장이 열려 있다고 판단한다.
    """
    rows = _holiday_rows()
    saturday = next(r for r in rows if r["bass_dt"] == "20260905")

    assert saturday["tr_day_yn"] == "Y", "픽스처가 이 함정을 담고 있어야 한다"
    assert saturday["opnd_yn"] == "N"
    assert is_open_day(rows, date(2026, 9, 5)) is False


def test_평일은_개장일이다() -> None:
    assert is_open_day(_holiday_rows(), date(2026, 9, 4)) is True


def test_표에_없는_날짜는_None() -> None:
    assert is_open_day(_holiday_rows(), date(2020, 1, 1)) is None


@pytest.mark.parametrize(
    ("when", "expected"),
    [
        (datetime(2026, 9, 4, 9, 0, tzinfo=KST), True),  # 개장 경계
        (datetime(2026, 9, 4, 13, 0, tzinfo=KST), True),
        (datetime(2026, 9, 4, 15, 30, tzinfo=KST), True),  # 마감 경계
        (datetime(2026, 9, 4, 8, 59, tzinfo=KST), False),
        (datetime(2026, 9, 4, 15, 31, tzinfo=KST), False),
        (datetime(2026, 9, 5, 13, 0, tzinfo=KST), False),  # 토요일 장중 시각
    ],
)
def test_장_운영시간_경계(when: datetime, expected: bool) -> None:
    assert is_market_open(_holiday_rows(), when) is expected


def test_표에_없는_평일은_열린_것으로_본다() -> None:
    """표는 며칠치만 온다. 모르는 평일을 닫힌 것으로 처리하면 멀쩡한 요청이 막힌다."""
    rows = _holiday_rows()
    assert is_market_open(rows, datetime(2030, 1, 3, 13, 0, tzinfo=KST)) is True  # 목
    assert is_market_open(rows, datetime(2030, 1, 5, 13, 0, tzinfo=KST)) is False  # 토


# --- 기간 시세 집계 -----------------------------------------------------


def _chart_rows() -> list[dict]:
    return load("inquire_daily_itemchartprice_005930")["output2"]


def test_기간별_조회범위_변환() -> None:
    """3M 이상은 일봉으로 받으면 100건 상한에 걸리므로 주봉·월봉으로 내린다."""
    today = date(2026, 9, 4)
    assert period_range("1W", today) == ("20260828", "20260904", "D")
    assert period_range("1M", today)[2] == "D"
    assert period_range("3M", today)[2] == "W"
    assert period_range("1Y", today)[2] == "M"
    # 모르는 값은 1M 로 떨어진다 — 스키마가 막지만 방어적으로 둔다
    assert period_range("XX", today) == period_range("1M", today)


def test_집계는_일별_배열을_반환하지_않는다() -> None:
    """⚠️ 100건 배열을 그대로 주면 이후 모든 LLM 라운드에 재전송된다."""
    out = summarize(_chart_rows(), "1M")
    for key, value in out.items():
        assert not isinstance(value, list), f"{key} 가 배열이다"


def test_집계_기본값() -> None:
    rows = _chart_rows()
    out = summarize(rows, "1M")

    assert out["dataPoints"] == len(rows)
    assert out["low"] < out["high"]
    assert out["trend"] in ("상승", "하락", "보합")
    assert out["volumeTrend"] in ("증가", "감소", "보합")
    assert out["from"] < out["to"], "KIS 는 최신순으로 준다. 뒤집어야 한다"
    assert out["from"].count("-") == 2, "LLM 이 날짜를 조립하지 않게 포맷까지 끝낸다"


def test_시작가_종가는_과거순_기준이다() -> None:
    """KIS 는 최신순으로 준다. 뒤집지 않으면 등락률 부호가 반대가 된다."""
    rows = _chart_rows()
    out = summarize(rows, "1M")

    newest, oldest = rows[0], rows[-1]
    assert out["startPrice"] == int(oldest["stck_clpr"])
    assert out["endPrice"] == int(newest["stck_clpr"])

    expected = round(
        (out["endPrice"] - out["startPrice"]) / out["startPrice"] * 100, 2
    )
    assert out["changeRate"] == expected


def test_종가_0인_휴장일_행은_제외한다() -> None:
    """그대로 두면 등락률이 -100% 가 된다."""
    rows = _chart_rows()
    padded = [*rows, {"stck_bsop_date": "20260101", "stck_clpr": "0", "acml_vol": "0"}]
    assert summarize(padded, "1M")["dataPoints"] == len(rows)


def test_빈_입력은_에러가_아니다() -> None:
    out = summarize([], "1M")
    assert out["dataPoints"] == 0
    assert "startPrice" not in out


def test_보합_판정() -> None:
    """소형 모델이 0.3% 를 '상승'이라 말하지 않게 서버가 라벨을 붙인다."""

    def rows(*closes: int) -> list[dict]:
        # KIS 는 최신순이므로 뒤집어 넣는다
        return [
            {
                "stck_bsop_date": f"2026090{i}",
                "stck_clpr": str(c),
                "stck_hgpr": str(c),
                "stck_lwpr": str(c),
                "acml_vol": "1000",
            }
            for i, c in reversed(list(enumerate(closes, 1)))
        ]

    assert summarize(rows(10000, 10030), "1W")["trend"] == "보합"  # +0.3%
    assert summarize(rows(10000, 10500), "1W")["trend"] == "상승"  # +5%
    assert summarize(rows(10000, 9500), "1W")["trend"] == "하락"  # -5%


# --- 투자의견 픽스처 ----------------------------------------------------


def test_투자의견에_증권사명이_있다() -> None:
    """💰 이게 없으면 '누가 한 말인지' 없는 목표주가만 남아 환각 방지가 반감된다.

    공식 샘플의 COLUMN_MAPPING 에는 mbcr_name 이 없다. 실호출로 확인했다.
    """
    rows = load("invest_opbysec_005930")["output"]
    assert rows
    for r in rows:
        assert r.get("mbcr_name"), "증권사명이 비어 있다"
        assert r.get("stck_bsop_date"), "날짜가 비어 있다"


def test_투자의견_표기_정규화() -> None:
    """💰 실측에서 같은 필드에 Buy / BUY / 매수 가 섞여 왔다.

    소형 모델이 이걸 세서 "5곳 중 4곳이 매수"를 만들면 틀린다.
    """
    for raw in ("Buy", "BUY", "buy", "매수", "적극매수", "Strong Buy", "Outperform"):
        assert normalize_opinion(raw) == "매수", raw
    for raw in ("Hold", "HOLD", "중립", "Neutral", "Market-Perform"):
        assert normalize_opinion(raw) == "중립", raw
    for raw in ("Sell", "매도", "Underperform"):
        assert normalize_opinion(raw) == "매도", raw

    # 모르는 표기는 지어내지 말고 원문을 그대로 둔다
    assert normalize_opinion("Not Rated") == "Not Rated"
    assert normalize_opinion("") is None
    assert normalize_opinion(None) is None


def test_픽스처에_섞인_표기가_실제로_들어있다() -> None:
    """픽스처가 한 표기로만 통일돼 있으면 정규화 코드가 죽어도 모른다."""
    labels = {r.get("invt_opnn") for r in load("invest_opbysec_005930")["output"]}
    assert len(labels) > 1, f"표기가 하나뿐이다: {labels}"
    assert {normalize_opinion(x) for x in labels} <= {"매수", "중립", "매도"}


def test_투자의견은_최신순으로_정렬된다() -> None:
    """💰 자르는 tool 에서 정렬이 틀리면 오래된 목표주가가 최신처럼 보인다."""
    rows = load("invest_opbysec_005930")["output"]
    dates = [str(r.get("stck_bsop_date") or "") for r in rows]
    ordered = sorted(dates, reverse=True)
    assert dates == ordered, "KIS 가 최신순으로 주지만 코드는 이걸 믿지 않고 재정렬한다"


def test_지수_응답에_상승_하락_종목수가_있다() -> None:
    """지수는 대형주에 끌려간다. 시장 폭은 종목 수로만 보인다."""
    out = load("inquire_index_price_0001")["output"]
    assert int(out["ascn_issu_cnt"]) > 0
    assert int(out["down_issu_cnt"]) > 0


# --- 장 마감 후 조회 (2026-09-21) --------------------------------------------


async def test_mock_에서_market_is_open_은_설정을_따른다(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import settings
    from app.guards.market import market_is_open

    monkeypatch.setattr(settings, "mock_market_closed", False)
    assert await market_is_open(None) is True  # type: ignore[arg-type]
    monkeypatch.setattr(settings, "mock_market_closed", True)
    assert await market_is_open(None) is False  # type: ignore[arg-type]


async def test_check_market_open_은_닫혀_있을_때만_던진다(monkeypatch: pytest.MonkeyPatch) -> None:
    """주문 경로(create_order_draft)용. 조회 tool 은 이제 이걸 부르지 않는다."""
    from app.config import settings
    from app.envelope import ErrorCode, ToolError
    from app.guards.market import check_market_open

    monkeypatch.setattr(settings, "mock_market_closed", True)
    with pytest.raises(ToolError) as e:
        await check_market_open(None)  # type: ignore[arg-type]
    assert e.value.code is ErrorCode.MARKET_CLOSED


def test_조회_tool_은_장_마감_가드를_부르지_않는다() -> None:
    """💰 사용자는 "얼마야"에 종가라도 들어야 한다. KIS 는 마감 후에도 종가를 준다.
    가드는 주문에만 남긴다 — 여기서 다시 붙이면 밤에 시세 질문이 전부 막힌다."""
    import inspect

    from app.tools import market, order, quote

    for tool in (quote.get_stock_quote, market.get_market_index, market.get_market_movers):
        src = inspect.getsource(tool)
        assert "check_market_open" not in src, tool.__name__
        assert "market_is_open" in src and '"marketOpen"' in src, tool.__name__
    assert "check_market_open" in inspect.getsource(order.create_order_draft)
