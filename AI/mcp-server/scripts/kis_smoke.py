"""KIS 연동 스모크 테스트 — 조회 전용.

    uv run python scripts/kis_smoke.py           # 전부
    uv run python scripts/kis_smoke.py price
    uv run python scripts/kis_smoke.py balance
    uv run python scripts/kis_smoke.py v12       # v1.2 신규 tool 재료 6종

주문 관련 호출은 일절 하지 않는다. 조회만 한다.

토큰은 `.kis_token.json` 에 캐시한다(gitignore 대상). KIS가 토큰 발급 빈도를
제한하므로 실행할 때마다 새로 받으면 곧 막힌다.

수집한 응답은 `tests/fixtures/kis/` 에 **마스킹해서** 저장한다. Mock 재료로
쓸 때는 `app/mocks/data/` 로 옮긴다 (그쪽은 손질본이라 별도 관리).
"""

from __future__ import annotations

import datetime as dt
import json
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TOKEN_CACHE = ROOT / ".kis_token.json"
FIXTURES = ROOT / "tests" / "fixtures" / "kis"

TR_PRICE = "FHKST01010100"
TR_BALANCE = "TTTC8434R"  # 실전. 모의는 VTTC8434R
TR_PSBL_ORDER = "TTTC8908R"  # 매수가능조회. 실전
TR_PSBL_SELL = "TTTC8408R"  # 매도가능수량조회. 실전
TR_HOLIDAY = "CTCA0903R"  # 국내휴장일조회
TR_HISTORY = "FHKST03010100"  # 기간별시세(일/주/월/년)
TR_INDEX = "FHPUP02100000"  # 국내업종 현재지수
TR_MOVERS = "FHPST01700000"  # 등락률 순위
TR_OPINION = "FHKST663400C0"  # 증권사별 투자의견
# 💰 주문체결조회는 TR 이 조회 기간으로 갈린다. 3개월을 넘으면 뒤쪽이다.
#    이 분기가 없으면 오래된 내역이 조용히 안 나온다.
TR_CCLD_RECENT = "TTTC0081R"  # 주식일별주문체결 · 3개월 이내 (모의 VTTC0081R)
TR_CCLD_OLD = "CTSC9215R"  # 주식일별주문체결 · 3개월 이전 (모의 VTSC9215R)

QUOTATIONS = "/uapi/domestic-stock/v1/quotations"
TRADING = "/uapi/domestic-stock/v1/trading"

# KIS 레이트리밋: 초과 시 HTTP 500 + msg_cd=EGW00201 "초당 거래건수를 초과하였습니다".
# 1.5초 간격이면 통과하는 것을 실측했다(2026-09-04). 정확한 한도는 미확정.
CALL_GAP = 1.5
_last_call = 0.0


# --- HTTP ---------------------------------------------------------------


def _request(method: str, path: str, *, params=None, body=None, headers=None) -> dict[str, Any]:
    global _last_call
    wait = CALL_GAP - (time.time() - _last_call)
    if wait > 0:
        time.sleep(wait)
    _last_call = time.time()

    url = settings.kis_base_url + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={"content-type": "application/json; charset=utf-8", **(headers or {})},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=10, context=ssl.create_default_context()) as r:
        return json.loads(r.read())


def _ymd(d: dt.date) -> str:
    return d.strftime("%Y%m%d")


def auth_headers(token: str, tr_id: str) -> dict[str, str]:
    return {
        "authorization": f"Bearer {token}",
        "appkey": settings.kis_appkey,
        "appsecret": settings.kis_appsecret,
        "tr_id": tr_id,
        "custtype": "P",
    }


def get_token() -> str:
    if TOKEN_CACHE.exists():
        cached = json.loads(TOKEN_CACHE.read_text())
        left = cached.get("expires_at", 0) - time.time()
        if left > 600:
            h, m = int(left / 3600), int(left % 3600 / 60)
            print(f"[token] 캐시 재사용 (만료까지 {h}시간 {m}분)")
            return cached["token"]

    print("[token] 신규 발급")
    res = _request(
        "POST",
        "/oauth2/tokenP",
        body={
            "grant_type": "client_credentials",
            "appkey": settings.kis_appkey,
            "appsecret": settings.kis_appsecret,
        },
    )
    expires_at = time.time() + int(res.get("expires_in", 86400))
    TOKEN_CACHE.write_text(json.dumps({"token": res["access_token"], "expires_at": expires_at}))
    print(f"[token] 발급 완료 · 만료 {res.get('access_token_token_expired')}")
    return res["access_token"]


# --- 마스킹 -------------------------------------------------------------


# 🔒 값과 무관하게 통째로 지우는 키. 계좌번호가 **문자열 안에 섞여** 들어온다.
#
# `ctx_area_fk100`(연속조회 컨텍스트)이 대표적이다. 계좌번호를 포함한 100자
# 패딩 문자열이라 "값이 secrets 와 정확히 일치할 때만 지운다"는 규칙으로는
# 걸러지지 않는다.
MASK_KEYS = frozenset(
    {
        "cano",
        "ctx_area_fk100",
        "ctx_area_nk100",
        "ctx_area_fk200",
        "ctx_area_nk200",
        "ctx_area_fk",
        "ctx_area_nk",
        # 🔒 주문체결조회(inquire-daily-ccld) 응답에 개인정보가 섞여 온다.
        # .env 의 비밀값과 무관한 값이라 키 이름으로만 걸러낼 수 있다.
        "ctac_tlno",  # 연락전화번호
        "inqr_ip_addr",  # 조회 IP
        "ordr_empno",  # 주문자 사번
        "ord_gno_brno",  # 주문채번지점번호
    }
)


def mask(obj: Any) -> Any:
    """픽스처 커밋용. 계좌번호·앱키를 지운다.

    🔒 세 겹으로 막는다.
      ① 키 이름이 MASK_KEYS 면 값 통째로
      ② 값이 비밀값과 정확히 일치하면 통째로
      ③ 값 **안에 비밀값이 섞여 있으면** 그 부분만
    ③이 없으면 연속조회 컨텍스트 같은 합성 문자열로 샌다.
    """
    secrets = [s for s in (settings.kis_cano, settings.kis_appkey, settings.kis_appsecret) if s]

    if isinstance(obj, dict):
        return {
            k: ("*" * len(v) if k.lower() in MASK_KEYS and isinstance(v, str) else mask(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [mask(v) for v in obj]
    if isinstance(obj, str):
        for s in secrets:
            if s in obj:
                obj = obj.replace(s, "*" * len(s))
        return obj
    return obj


def save_fixture(name: str, payload: dict[str, Any]) -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    path = FIXTURES / name
    path.write_text(json.dumps(mask(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  픽스처 저장 → {path.relative_to(ROOT)} (계좌번호 마스킹됨)")


# --- 조회 ---------------------------------------------------------------


def check_price(token: str, symbol: str = "005930") -> None:
    print(f"\n{'=' * 60}\n현재가 조회 · {symbol}\n{'=' * 60}")
    res = _request(
        "GET",
        "/uapi/domestic-stock/v1/quotations/inquire-price",
        params={"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol},
        headers=auth_headers(token, TR_PRICE),
    )
    print(f"rt_cd={res.get('rt_cd')} {res.get('msg1', '').strip()}")
    out = res.get("output") or {}
    if not out:
        print(json.dumps(res, ensure_ascii=False, indent=2)[:1500])
        return

    print(f"  현재가   {int(out['stck_prpr']):,}원")
    print(f"  호가단위 {out.get('aspr_unit')}원")
    print(f"  상/하한  {int(out['stck_mxpr']):,} / {int(out['stck_llam']):,}")
    print(f"  정지여부 temp_stop_yn={out.get('temp_stop_yn')} mang={out.get('mang_issu_cls_code')}")
    save_fixture(f"inquire_price_{symbol}.json", res)


def check_balance(token: str) -> None:
    print(f"\n{'=' * 60}\n잔고 조회\n{'=' * 60}")
    if not settings.kis_cano:
        print("KIS_CANO 가 비어 있다. .env 에 계좌번호를 넣어야 한다.")
        return

    res = _request(
        "GET",
        "/uapi/domestic-stock/v1/trading/inquire-balance",
        params={
            "CANO": settings.kis_cano,
            "ACNT_PRDT_CD": settings.kis_acnt_prdt_cd,
            "AFHR_FLPR_YN": "N",
            "OFL_YN": "",
            "INQR_DVSN": "02",
            "UNPR_DVSN": "01",
            "FUND_STTL_ICLD_YN": "N",
            "FNCG_AMT_AUTO_RDPT_YN": "N",
            "PRCS_DVSN": "01",
            "CTX_AREA_FK100": "",
            "CTX_AREA_NK100": "",
        },
        headers=auth_headers(token, TR_BALANCE),
    )
    print(f"rt_cd={res.get('rt_cd')} {res.get('msg1', '').strip()}")

    holdings = res.get("output1") or []
    summary = (res.get("output2") or [{}])[0]

    # ★ 최대 관심사 — 매도가능수량 필드가 있는가
    print(f"\n[output1] 보유종목 {len(holdings)}건")
    if holdings:
        print(f"  필드 {len(holdings[0])}개:")
        print("    " + ", ".join(sorted(holdings[0].keys())))
        print("\n  보유 내역:")
        for h in holdings:
            print(
                f"    {h.get('pdno')} {h.get('prdt_name', ''):14} "
                f"보유 {h.get('hldg_qty')} / 주문가능 {h.get('ord_psbl_qty')}"
            )
    else:
        print("  보유 종목 없음 — 매도가능수량 필드를 확인하려면 1주라도 매수한 뒤 다시 조회할 것")

    print(f"\n[output2] 계좌 요약 · 필드 {len(summary)}개")
    if summary:
        print("    " + ", ".join(sorted(summary.keys())))
        for k in ("dnca_tot_amt", "prvs_rcdl_excc_amt", "tot_evlu_amt", "evlu_pfls_smtl_amt"):
            if k in summary:
                print(f"  {k:22} {int(float(summary[k])):,}")

    save_fixture("inquire_balance.json", res)


def check_psbl_order(token: str, symbol: str = "005930", price: int = 250000) -> None:
    """매수가능조회. 잔고조회에 없는 '주문가능현금'의 출처 후보."""
    print(f"\n{'=' * 60}\n매수가능조회 · {symbol} @ {price:,}원\n{'=' * 60}")
    if not settings.kis_cano:
        print("KIS_CANO 가 비어 있다.")
        return

    res = _request(
        "GET",
        "/uapi/domestic-stock/v1/trading/inquire-psbl-order",
        params={
            "CANO": settings.kis_cano,
            "ACNT_PRDT_CD": settings.kis_acnt_prdt_cd,
            "PDNO": symbol,
            "ORD_UNPR": str(price),
            "ORD_DVSN": "00",  # 지정가
            "CMA_EVLU_AMT_ICLD_YN": "N",
            "OVRS_ICLD_YN": "N",
        },
        headers=auth_headers(token, TR_PSBL_ORDER),
    )
    print(f"rt_cd={res.get('rt_cd')} {res.get('msg1', '').strip()}")

    out = res.get("output") or {}
    if not out:
        print(json.dumps(res, ensure_ascii=False, indent=2)[:1500])
        return

    print(f"\n필드 {len(out)}개:")
    print("  " + ", ".join(sorted(out.keys())))
    print("\n값:")
    for k, v in sorted(out.items()):
        print(f"  {k:26} {v}")

    save_fixture(f"inquire_psbl_order_{symbol}.json", res)


# --- v1.2 신규 tool 재료 -------------------------------------------------


def _head(title: str) -> None:
    print(f"\n{'=' * 60}\n{title}\n{'=' * 60}")


def _summary(res: dict[str, Any], key: str) -> list[dict[str, Any]]:
    rows = res.get(key)
    if isinstance(rows, dict):
        rows = [rows]
    rows = rows or []
    print(f"  {key}: {len(rows)}건" + (f" · 필드 {len(rows[0])}개" if rows else ""))
    return rows


def check_psbl_sell(token: str, symbol: str = "005930") -> None:
    """매도가능수량조회. 잔고조회와 달리 종목 1개만 물으므로 연속조회가 없다."""
    _head(f"매도가능수량조회 · {symbol}")
    if not settings.kis_cano:
        print("KIS_CANO 가 비어 있다.")
        return
    res = _request(
        "GET",
        f"{TRADING}/inquire-psbl-sell",
        params={
            "CANO": settings.kis_cano,
            "ACNT_PRDT_CD": settings.kis_acnt_prdt_cd,
            "PDNO": symbol,
        },
        headers=auth_headers(token, TR_PSBL_SELL),
    )
    print(f"rt_cd={res.get('rt_cd')} {res.get('msg1', '').strip()}")
    for row in _summary(res, "output"):
        print(f"    잔고 {row.get('cblc_qty')} / 주문가능 {row.get('ord_psbl_qty')}")
    save_fixture(f"inquire_psbl_sell_{symbol}.json", res)


def check_holiday(token: str) -> None:
    """국내휴장일조회. 기준일부터 여러 건이 한 번에 온다."""
    _head("국내휴장일조회")
    res = _request(
        "GET",
        f"{QUOTATIONS}/chk-holiday",
        params={"BASS_DT": _ymd(dt.date.today()), "CTX_AREA_NK": "", "CTX_AREA_FK": ""},
        headers=auth_headers(token, TR_HOLIDAY),
    )
    print(f"rt_cd={res.get('rt_cd')} {res.get('msg1', '').strip()}")
    for row in _summary(res, "output")[:5]:
        # 💰 tr_day_yn 은 토·일에도 Y 다. 장 개장 판정은 opnd_yn 으로 한다.
        print(
            f"    {row.get('bass_dt')} 개장 {row.get('opnd_yn')} "
            f"영업 {row.get('bzdy_yn')} 거래 {row.get('tr_day_yn')}"
        )
    save_fixture("chk_holiday.json", res)


def check_history(token: str, symbol: str = "005930", days: int = 30) -> None:
    """기간별시세. output1=종목요약(종목명 포함), output2=일별 배열."""
    _head(f"기간별시세 · {symbol} · 최근 {days}일 (일봉)")
    today = dt.date.today()
    res = _request(
        "GET",
        f"{QUOTATIONS}/inquire-daily-itemchartprice",
        params={
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_INPUT_ISCD": symbol,
            "FID_INPUT_DATE_1": _ymd(today - dt.timedelta(days=days)),
            "FID_INPUT_DATE_2": _ymd(today),
            "FID_PERIOD_DIV_CODE": "D",
            "FID_ORG_ADJ_PRC": "0",
        },
        headers=auth_headers(token, TR_HISTORY),
    )
    print(f"rt_cd={res.get('rt_cd')} {res.get('msg1', '').strip()}")
    for row in _summary(res, "output1"):
        print(f"    종목명 {row.get('hts_kor_isnm')} · 현재가 {row.get('stck_prpr')}")
    rows = _summary(res, "output2")
    for row in rows[:3]:
        print(f"    {row.get('stck_bsop_date')} 종가 {row.get('stck_clpr')}")
    save_fixture(f"inquire_daily_itemchartprice_{symbol}.json", res)


def check_index(token: str) -> None:
    """국내업종 현재지수. 상승·하락 종목 수까지 온다."""
    for iscd, name in (("0001", "코스피"), ("1001", "코스닥")):
        _head(f"업종 현재지수 · {iscd} ({name})")
        res = _request(
            "GET",
            f"{QUOTATIONS}/inquire-index-price",
            params={"FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": iscd},
            headers=auth_headers(token, TR_INDEX),
        )
        print(f"rt_cd={res.get('rt_cd')} {res.get('msg1', '').strip()}")
        for row in _summary(res, "output"):
            print(
                f"    {row.get('bstp_nmix_prpr')} ({row.get('bstp_nmix_prdy_ctrt')}%) "
                f"상승 {row.get('ascn_issu_cnt')} / 하락 {row.get('down_issu_cnt')}"
            )
        save_fixture(f"inquire_index_price_{iscd}.json", res)


def check_movers(token: str) -> None:
    """등락률 순위.

    💰 FID_INPUT_CNT_1 은 조회 건수가 아니라 **누적일수**다. 0 이 당일 기준.
    💰 FID_VOL_CNT(최소 거래량) 하한이 없으면 유동성 없는 종목이 1위로 올라온다.
    """
    base = {
        "FID_COND_MRKT_DIV_CODE": "J",
        "FID_COND_SCR_DIV_CODE": "20170",
        "FID_INPUT_ISCD": "0000",
        "FID_RANK_SORT_CLS_CODE": "0",
        "FID_INPUT_CNT_1": "0",
        "FID_PRC_CLS_CODE": "0",
        "FID_INPUT_PRICE_1": "",
        "FID_INPUT_PRICE_2": "",
        "FID_VOL_CNT": "100000",
        "FID_TRGT_CLS_CODE": "0" * 9,
        "FID_TRGT_EXLS_CLS_CODE": "0" * 10,
        "FID_DIV_CLS_CODE": "0",
        "FID_RSFL_RATE1": "",
        "FID_RSFL_RATE2": "",
    }
    for sort_code, slug, label in (("0", "up", "상승"), ("1", "down", "하락")):
        _head(f"등락률 순위 · {label}")
        res = _request(
            "GET",
            "/uapi/domestic-stock/v1/ranking/fluctuation",
            params={**base, "FID_RANK_SORT_CLS_CODE": sort_code},
            headers=auth_headers(token, TR_MOVERS),
        )
        print(f"rt_cd={res.get('rt_cd')} {res.get('msg1', '').strip()}")
        for row in _summary(res, "output")[:5]:
            print(
                f"    {row.get('stck_shrn_iscd')} {row.get('hts_kor_isnm', ''):16} "
                f"{row.get('prdy_ctrt')}%"
            )
        save_fixture(f"fluctuation_{slug}.json", res)


def check_opinion(token: str, symbol: str = "005930", days: int = 90) -> None:
    """증권사별 투자의견. mbcr_name(증권사명)이 여기 있다."""
    _head(f"증권사별 투자의견 · {symbol} · 최근 {days}일")
    today = dt.date.today()
    res = _request(
        "GET",
        f"{QUOTATIONS}/invest-opbysec",
        params={
            "FID_COND_MRKT_DIV_CODE": "J",
            "FID_COND_SCR_DIV_CODE": "16634",
            "FID_INPUT_ISCD": symbol,
            "FID_DIV_CLS_CODE": "0",
            "FID_INPUT_DATE_1": _ymd(today - dt.timedelta(days=days)),
            "FID_INPUT_DATE_2": _ymd(today),
        },
        headers=auth_headers(token, TR_OPINION),
    )
    print(f"rt_cd={res.get('rt_cd')} {res.get('msg1', '').strip()}")
    for row in _summary(res, "output")[:5]:
        print(
            f"    {row.get('stck_bsop_date')} {row.get('mbcr_name', ''):10} "
            f"{row.get('invt_opnn', ''):6} 목표 {row.get('hts_goal_prc')}"
        )
    save_fixture(f"invest_opbysec_{symbol}.json", res)


def check_order_history(token: str, days: int = 7) -> None:
    """주식일별주문체결조회.

    💰 TR 이 조회 기간으로 갈린다. 3개월을 넘으면 CTSC9215R 이다.
    🔒 응답에 전화번호·IP·사번이 들어 있다. MASK_KEYS 가 지운다.
    """
    _head(f"주문체결조회 · 최근 {days}일")
    if not settings.kis_cano:
        print("KIS_CANO 가 비어 있다.")
        return

    today = dt.date.today()
    tr = TR_CCLD_RECENT if days <= 90 else TR_CCLD_OLD
    res = _request(
        "GET",
        f"{TRADING}/inquire-daily-ccld",
        params={
            "CANO": settings.kis_cano,
            "ACNT_PRDT_CD": settings.kis_acnt_prdt_cd,
            "INQR_STRT_DT": _ymd(today - dt.timedelta(days=days)),
            "INQR_END_DT": _ymd(today),
            "SLL_BUY_DVSN_CD": "00",  # 전체
            "CCLD_DVSN": "00",  # 전체 (01 체결 / 02 미체결)
            "INQR_DVSN": "00",  # 역순 — 최신부터
            "INQR_DVSN_3": "00",
            "PDNO": "",
            "ORD_GNO_BRNO": "",
            "ODNO": "",
            "INQR_DVSN_1": "",
            "EXCG_ID_DVSN_CD": "KRX",
            "CTX_AREA_FK100": "",
            "CTX_AREA_NK100": "",
        },
        headers=auth_headers(token, tr),
    )
    print(f"rt_cd={res.get('rt_cd')} {res.get('msg1', '').strip()}  (TR={tr})")
    for row in _summary(res, "output1")[:10]:
        print(
            f"    {row.get('odno')} {row.get('pdno')} {row.get('prdt_name', ''):10} "
            f"{row.get('sll_buy_dvsn_cd_name', ''):6} {row.get('ord_dvsn_name', ''):5} "
            f"주문 {row.get('ord_qty')} / 체결 {row.get('tot_ccld_qty')} "
            f"/ 잔여 {row.get('rmn_qty')}"
        )
    save_fixture("inquire_daily_ccld.json", res)


# --- main ---------------------------------------------------------------


def main() -> int:
    if not settings.kis_appkey or not settings.kis_appsecret:
        print("KIS_APPKEY / KIS_APPSECRET 가 비어 있다 (.env 확인)", file=sys.stderr)
        return 1

    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    v12 = what in ("all", "v12")
    try:
        token = get_token()
        if what in ("all", "price"):
            check_price(token)
        if what in ("all", "balance"):
            check_balance(token)
        if what in ("all", "psbl"):
            check_psbl_order(token)
        if v12 or what == "psbl_sell":
            check_psbl_sell(token)
        if v12 or what == "holiday":
            check_holiday(token)
        if v12 or what == "history":
            check_history(token)
        if v12 or what == "index":
            check_index(token)
        if v12 or what == "movers":
            check_movers(token)
        if v12 or what == "opinion":
            check_opinion(token)
        if v12 or what == "ccld":
            check_order_history(token)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        if "EGW00201" in body:
            msg = f"\n레이트리밋에 걸렸다 (CALL_GAP={CALL_GAP}s). 간격을 늘려 볼 것."
            print(msg, file=sys.stderr)
        print(f"\n[HTTP {e.code}] {body}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
