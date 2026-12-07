"""KIS 데이터 소스.

**Mock / 실연동 분기는 오직 여기 한 군데다.** 이 위의 변환·검증 로직은 양쪽에서
똑같이 동작한다. "Mock이라 대충 도는" 게 아니라 KIS만 가짜다.

반환값은 **KIS 응답 원형 그대로**다. 우리 응답 형태로의 변환은 tool 쪽에서 한다.
그래야 실연동으로 바꿔도 tool 코드가 그대로 살아남는다.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

import httpx

from app.config import settings
from app.envelope import ErrorCode, ToolError
from app.mocks import load

if TYPE_CHECKING:
    from app.auth.context import RequestContext
    from app.auth.credentials import KisCredentials

logger = logging.getLogger(__name__)

# KIS `ORD_DVSN` 주문구분. 매수가능조회도 주문과 같은 값을 받는다.
#
# 💰 **주문 유형에 맞는 값을 넘겨야 KIS 가 맞는 답을 준다.** 시장가인데 `"00"`
# 으로 물으면 "그 단가의 지정가로 몇 주"라는 다른 질문의 답이 온다. 2026-09-23
# 까지 `"00"` 고정이었고, 그래서 시장가 매수가능수량을 우리가 직접 나눗셈으로
# 추정하고 있었다. KIS 가 어느 단가로 계산했는지는 응답 `psbl_qty_calc_unpr` 에 온다.
ORD_DVSN_LIMIT = "00"
ORD_DVSN_MARKET = "01"


class KisClient(Protocol):
    async def inquire_price(self, symbol: str) -> dict[str, Any]: ...
    async def inquire_balance(self) -> dict[str, Any]: ...
    async def inquire_psbl_order(
        self, symbol: str, price: int, ord_dvsn: str = ORD_DVSN_LIMIT
    ) -> dict[str, Any]: ...
    async def inquire_daily_ccld(
        self, start: str, end: str, ccld_dvsn: str = "00"
    ) -> dict[str, Any]: ...
    # --- v1.2 시장 tool ---
    async def chk_holiday(self, base_date: str) -> dict[str, Any]: ...
    async def inquire_daily_chart(
        self, symbol: str, start: str, end: str, period: str
    ) -> dict[str, Any]: ...
    async def inquire_index_price(self, index_code: str) -> dict[str, Any]: ...
    async def fluctuation(self, market_code: str, sort_code: str) -> dict[str, Any]: ...
    async def invest_opbysec(self, symbol: str, start: str, end: str) -> dict[str, Any]: ...


def _master() -> dict[str, dict[str, str]]:
    return {s["symbol"]: s for s in load("stock_master")["stocks"]}


class MockKisClient:
    """픽스처로 응답한다. KIS를 호출하지 않는다."""

    async def inquire_price(self, symbol: str) -> dict[str, Any]:
        if symbol not in _master():
            raise ToolError(ErrorCode.INVALID_SYMBOL)
        res = load("inquire_price_005930")
        # 픽스처는 005930 한 종목만 있다. 마스터에 있는 종목이면 코드만 바꿔
        # 같은 시세로 응답한다 — 시세값 자체는 Mock 단계에서 의미가 없다.
        res["output"]["stck_shrn_iscd"] = symbol
        return res

    async def inquire_balance(self) -> dict[str, Any]:
        return load("inquire_balance")

    async def inquire_psbl_order(
        self, symbol: str, price: int, ord_dvsn: str = ORD_DVSN_LIMIT
    ) -> dict[str, Any]:
        if symbol not in _master():
            raise ToolError(ErrorCode.INVALID_SYMBOL)
        market = ord_dvsn == ORD_DVSN_MARKET
        res = load("inquire_psbl_order_005930")
        out = res["output"]
        # 요청 단가를 반영해 수량을 다시 계산한다. 그래야 price 파라미터가
        # 실제로 동작하는지 LangGraph가 확인할 수 있다.
        #
        # 💰 **시장가는 넘긴 단가를 무시하고 상한가로 계산한다.** 체결가를 모르니
        # 증거금을 최대로 잡는 것이다. 실계좌 실측(2026-09-23) — 현재가 285,000
        # 종목에 ORD_UNPR=285000 을 넣어도 `01` 이면 psbl_qty_calc_unpr 이
        # 상한가 359,000 으로 돌아왔다. Mock 이 현재가로 계산하면 실연동보다
        # 관대해져서, Mock 에서 통과한 주문이 실연동에서 거절된다.
        cash = int(out["ord_psbl_cash"])
        unpr = int(load("inquire_price_005930")["output"]["stck_mxpr"]) if market else price
        out["psbl_qty_calc_unpr"] = str(unpr)
        out["nrcvb_buy_qty"] = str(cash // unpr if unpr > 0 else 0)
        out["nrcvb_buy_amt"] = str((cash // unpr) * unpr if unpr > 0 else 0)
        return res

    async def inquire_daily_ccld(
        self, start: str, end: str, ccld_dvsn: str = "00"
    ) -> dict[str, Any]:
        res = load("inquire_daily_ccld")
        # KIS 는 CCLD_DVSN 을 서버에서 걸러 준다. Mock 도 같게 만들어야
        # 파라미터가 실제로 동작하는지 확인할 수 있다.
        if ccld_dvsn in ("01", "02"):
            filled = ccld_dvsn == "01"
            res["output1"] = [
                r for r in res["output1"] if (int(r.get("tot_ccld_qty") or 0) > 0) is filled
            ]
        return res

    # --- v1.2 시장 tool -------------------------------------------------

    async def chk_holiday(self, base_date: str) -> dict[str, Any]:
        # 픽스처는 2026-09-04 기준 24일치다. 날짜 무관하게 같은 표를 돌려준다 —
        # 장 운영 판정 자체는 `app/guards/market.py` 의 순수 함수가 하고,
        # 그쪽이 표에 없는 날짜를 어떻게 다루는지 테스트가 못 박고 있다.
        return load("chk_holiday")

    async def inquire_daily_chart(
        self, symbol: str, start: str, end: str, period: str
    ) -> dict[str, Any]:
        if symbol not in _master():
            raise ToolError(ErrorCode.INVALID_SYMBOL)
        res = load("inquire_daily_itemchartprice_005930")
        # 픽스처는 005930 일봉뿐이다. 코드·종목명만 갈아끼운다 —
        # 시세값 자체는 Mock 단계에서 의미가 없다.
        res["output1"]["stck_shrn_iscd"] = symbol
        res["output1"]["hts_kor_isnm"] = _master()[symbol]["name"]
        return res

    async def inquire_index_price(self, index_code: str) -> dict[str, Any]:
        try:
            return load(f"inquire_index_price_{index_code}")
        except FileNotFoundError:
            # 픽스처가 없는 지수(코스피200 등)는 코스피로 대체한다.
            return load("inquire_index_price_0001")

    async def fluctuation(self, market_code: str, sort_code: str) -> dict[str, Any]:
        # 픽스처는 전체 시장 기준 둘뿐이라 market_code 는 Mock 에서 무시된다.
        return load("fluctuation_down" if sort_code == "1" else "fluctuation_up")

    async def invest_opbysec(self, symbol: str, start: str, end: str) -> dict[str, Any]:
        if symbol not in _master():
            raise ToolError(ErrorCode.INVALID_SYMBOL)
        if symbol != "005930":
            # 💰 의견이 없는 종목은 에러가 아니라 빈 목록이다. 이 경로를 Mock 에서
            # 재현해야 LangGraph 가 "의견 없음" 응대를 짤 수 있다.
            return {"output": [], "rt_cd": "0", "msg1": "조회할 내용이 없습니다."}
        return load("invest_opbysec_005930")


# --- 실연동 ---------------------------------------------------------------

QUOTATIONS = "/uapi/domestic-stock/v1/quotations"
TRADING = "/uapi/domestic-stock/v1/trading"
RANKING = "/uapi/domestic-stock/v1/ranking"

# 실전 TR. 모의는 접두어가 다르다(TTTC→VTTC). 상수로 묶어 오타를 막는다.
TR_PRICE = "FHKST01010100"
TR_BALANCE = "TTTC8434R"
TR_PSBL_ORDER = "TTTC8908R"
TR_HOLIDAY = "CTCA0903R"
TR_HISTORY = "FHKST03010100"
TR_INDEX = "FHPUP02100000"
TR_MOVERS = "FHPST01700000"
TR_OPINION = "FHKST663400C0"
# 💰 주문체결조회는 **조회 기간으로 TR 이 갈린다.** 3개월을 넘으면 뒤쪽이다.
TR_CCLD_RECENT = "TTTC0081R"
TR_CCLD_OLD = "CTSC9215R"
CCLD_SPLIT_DAYS = 90

# 💰 레이트리밋은 HTTP 429 가 아니라 **500 + msg_cd** 로 온다.
# 상태 코드만 보면 UPSTREAM_ERROR(재시도 불가)로 잘못 매핑된다.
#
# 💰 **코드가 하나가 아니다.** 같은 "초당 거래건수 초과"를 KIS 가 다른 코드로 보낸다.
# EGW00215 는 실연동 중 inquire-balance 2연타로 실측했다 (2026-09-18) — 하나만
# 보고 있어서 사용자에게 "증권사 시스템 문제"로 보이고 재시도 안내가 나가지 않았다.
#   EGW00201  초당 거래건수를 초과하였습니다
#   EGW00215  원장에서 허용 가능한 초당 거래건수를 초과하였습니다
#   EGW00133  거래건수 초과 (토큰 발급 경로에서 관측)
MSG_RATE_LIMITED = frozenset({"EGW00201", "EGW00215", "EGW00133"})

_http: httpx.AsyncClient | None = None


def _http_client() -> httpx.AsyncClient:
    """커넥션을 재사용한다. 요청마다 새로 만들면 TLS 핸드셰이크가 매번 붙는다."""
    global _http
    if _http is None:
        _http = httpx.AsyncClient(
            base_url=settings.kis_base_url,
            timeout=settings.kis_timeout,
            headers={"content-type": "application/json; charset=utf-8"},
        )
    return _http


async def close_http() -> None:
    global _http
    if _http is not None:
        await _http.aclose()
        _http = None


def _log_call(tr_id: str, started: float, *, status: int | None, cause: str | None = None) -> None:
    """KIS 왕복 한 번에 한 줄.

    tool 로그의 durationMs 는 **합계**라 "우리가 느린가, KIS 가 느린가"를 못 가른다.
    이 줄이 있어야 `tool 시간 − KIS 시간 = 우리 시간` 이 되고, 부하 테스트에서
    병목이 어느 쪽인지 로그만 보고 결론 낼 수 있다.

    🔒 URL·파라미터·헤더·응답 본문은 싣지 않는다. URL 에 계좌번호(CANO)가 쿼리로
    들어가고 헤더에 앱키가 있다. 남기는 건 tr_id·상태코드·시간뿐이다.

    연결 실패도 남긴다 — 타임아웃이 얼마 만에 났는지가 곧 KIS 상태다.
    """
    extra: dict[str, Any] = {
        "trId": tr_id,
        "durationMs": round((time.perf_counter() - started) * 1000, 1),
    }
    if status is not None:
        extra["status"] = status
    if cause is not None:
        extra["cause"] = cause
        logger.warning("KIS 연결 실패", extra=extra)
    else:
        logger.info("KIS 호출", extra=extra)


def ccld_tr(start: str) -> str:
    """조회 시작일이 3개월을 넘으면 TR 이 갈린다.

    💰 틀린 TR 을 쓰면 에러가 아니라 **빈 결과**가 온다. 사용자에게는 "주문 내역이
    없습니다"로 보여서 버그를 알아챌 수 없다.
    """
    try:
        days = (datetime.now().date() - datetime.strptime(start, "%Y%m%d").date()).days
    except ValueError:
        return TR_CCLD_RECENT
    return TR_CCLD_RECENT if days <= CCLD_SPLIT_DAYS else TR_CCLD_OLD


class LiveKisClient:
    """실제 KIS 조회. **주문 API 는 부르지 않는다.**

    🔒 예외에 URL 을 싣지 않는다. 계좌 관련 조회는 `CANO` 가 **쿼리 파라미터**로
    들어가서, `raise_for_status()` 가 만드는 메시지에 계좌번호가 통째로 딸려
    나온다. 그래서 상태 코드를 직접 보고 우리 예외로 바꾼다.
    """

    def __init__(self, cred: KisCredentials) -> None:
        self._cred = cred

    def __repr__(self) -> str:  # pragma: no cover - 방어적
        """🔒 자격증명을 들고 있으므로 기본 repr 을 쓰지 않는다."""
        return f"LiveKisClient(environment={self._cred.environment!r})"

    # --- HTTP -----------------------------------------------------------

    def _headers(self, tr_id: str) -> dict[str, str]:
        """🔒 이 dict 을 로그에 찍지 말 것.

        `authorization` 은 httpx 가 `[secure]` 로 가려 주지만 `appkey`·`appsecret`
        은 표준 헤더가 아니라 **평문으로 남는다.** 하필 KIS 가 앱키를 커스텀
        헤더로 받는다.
        """
        return {
            "authorization": f"Bearer {self._cred.access_token}",
            "appkey": self._cred.app_key,
            "appsecret": self._cred.app_secret,
            "tr_id": tr_id,
            "custtype": "P",
        }

    def _account(self) -> dict[str, str]:
        return {"CANO": self._cred.cano, "ACNT_PRDT_CD": self._cred.acnt_prdt_cd}

    async def _get(self, path: str, params: dict[str, str], tr_id: str) -> dict[str, Any]:
        """💰 레이트리밋이면 **한 번만** 즉시 다시 부른다.

        2026-09-18 실측 — `EGW00215` 는 우리 호출 속도와 무관하게 산발적으로 난다.
        간격 없이 5연타는 전부 통과했는데 1.5초 간격에서 절반이 실패했다. 호출을
        늦춰도 나아지지 않으므로 간격 제어는 답이 아니다. 대신 **즉시 재시도가
        통한다** — 실패 응답이 73ms 로 빨리 오고, 바로 다시 부르면 성공했다.

        🔒 **조회만 재시도한다.** 주문은 접수 여부를 알 수 없어 재시도가 중복 체결로
        이어지는데, 이 클라이언트에는 주문 경로 자체가 없다(조회 9종). 주문을 여기에
        추가하는 순간 이 재시도가 위험해지므로, 그때는 이 메서드를 나눠야 한다.

        💰 **1회로 끝낸다.** 진짜 초당 제한(`EGW00201`)일 수도 있어 계속 두드리면
        상황을 악화시킨다. 예산도 이유다 — agent 가 MCP 호출에 8초를 건다
        (`mcp_timeout_seconds`). 재시도 대상이 **타임아웃이 아니라 빠른 실패 응답**
        이라 비용이 작지만, 무한이면 그 전제가 깨진다.
        """
        try:
            return await self._get_once(path, params, tr_id)
        except ToolError as first:
            if first.code is not ErrorCode.RATE_LIMITED:
                raise
        logger.info("KIS 레이트리밋 재시도", extra={"trId": tr_id})
        return await self._get_once(path, params, tr_id)

    async def _get_once(self, path: str, params: dict[str, str], tr_id: str) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            res = await _http_client().get(path, params=params, headers=self._headers(tr_id))
        except httpx.TimeoutException as e:
            # 💰 조회는 재시도해도 되지만 RETRYABLE 에 넣지 않는다. 주문 경로가
            # 같은 코드를 쓰는데, 주문은 접수 여부를 알 수 없어 재시도가 위험하다.
            _log_call(tr_id, started, status=None, cause="timeout")
            raise ToolError(ErrorCode.UPSTREAM_TIMEOUT) from e
        except httpx.HTTPError as e:
            # 🔒 예외 객체를 메시지에 넣지 않는다. 타입 이름만 남긴다.
            _log_call(tr_id, started, status=None, cause=type(e).__name__)
            raise ToolError(ErrorCode.UPSTREAM_ERROR) from e

        _log_call(tr_id, started, status=res.status_code)
        return self._parse(res, tr_id)

    def _parse(self, res: httpx.Response, tr_id: str) -> dict[str, Any]:
        """🔒 상태 코드와 tr_id 만 남긴다. URL·헤더·본문은 남기지 않는다."""
        try:
            body: dict[str, Any] = res.json()
        except ValueError:
            body = {}

        msg_cd = str(body.get("msg_cd") or "")
        # 💰 레이트리밋 판정이 상태 코드보다 **먼저**다. 500 으로 오기 때문이다.
        if msg_cd in MSG_RATE_LIMITED:
            raise ToolError(ErrorCode.RATE_LIMITED)
        if res.status_code == 401:
            # 토큰 갱신은 Java 몫이다. MCP 는 발급할 수 없다.
            raise ToolError(ErrorCode.AUTH_EXPIRED)
        if res.status_code == 403:
            raise ToolError(ErrorCode.AUTH_FAILED)
        if res.status_code >= 400:
            logger.warning(
                "KIS 오류 응답",
                extra={"trId": tr_id, "status": res.status_code, "msgCd": msg_cd},
            )
            raise ToolError(ErrorCode.UPSTREAM_ERROR)

        # rt_cd 는 HTTP 200 안에서 갈린다. "0" 만 정상이다.
        if str(body.get("rt_cd") or "") != "0":
            logger.warning(
                "KIS 처리 실패",
                extra={"trId": tr_id, "rtCd": body.get("rt_cd"), "msgCd": msg_cd},
            )
            raise ToolError(ErrorCode.UPSTREAM_ERROR)
        return body

    # --- 조회 -----------------------------------------------------------

    async def inquire_price(self, symbol: str) -> dict[str, Any]:
        return await self._get(
            f"{QUOTATIONS}/inquire-price",
            {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": symbol},
            TR_PRICE,
        )

    async def inquire_balance(self) -> dict[str, Any]:
        # 💰 연속조회 API 다. 지금은 첫 페이지만 읽는다 — 보유 종목이 많으면
        # 뒷 페이지가 통째로 빠진다. 개발 계좌에선 재현되지 않는다.
        return await self._get(
            f"{TRADING}/inquire-balance",
            {
                **self._account(),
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
            TR_BALANCE,
        )

    async def inquire_psbl_order(
        self, symbol: str, price: int, ord_dvsn: str = ORD_DVSN_LIMIT
    ) -> dict[str, Any]:
        return await self._get(
            f"{TRADING}/inquire-psbl-order",
            {
                **self._account(),
                "PDNO": symbol,
                "ORD_UNPR": str(price),
                "ORD_DVSN": ord_dvsn,
                "CMA_EVLU_AMT_ICLD_YN": "N",
                "OVRS_ICLD_YN": "N",
            },
            TR_PSBL_ORDER,
        )

    async def inquire_daily_ccld(
        self, start: str, end: str, ccld_dvsn: str = "00"
    ) -> dict[str, Any]:
        """🔒 응답에 개인정보가 있다 — ctac_tlno·inqr_ip_addr·ordr_empno·ord_gno_brno.

        **tool 응답에도 로그에도 싣지 않는다.** 매퍼가 화이트리스트라 통과하지
        못하지만, 이 반환값을 통째로 찍는 코드를 새로 쓰면 그때 샌다.
        """
        return await self._get(
            f"{TRADING}/inquire-daily-ccld",
            {
                **self._account(),
                "INQR_STRT_DT": start,
                "INQR_END_DT": end,
                "SLL_BUY_DVSN_CD": "00",  # 전체
                "CCLD_DVSN": ccld_dvsn,  # 00 전체 / 01 체결 / 02 미체결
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
            ccld_tr(start),
        )

    # --- v1.2 시장 tool -------------------------------------------------

    async def chk_holiday(self, base_date: str) -> dict[str, Any]:
        return await self._get(
            f"{QUOTATIONS}/chk-holiday",
            {"BASS_DT": base_date, "CTX_AREA_NK": "", "CTX_AREA_FK": ""},
            TR_HOLIDAY,
        )

    async def inquire_daily_chart(
        self, symbol: str, start: str, end: str, period: str
    ) -> dict[str, Any]:
        return await self._get(
            f"{QUOTATIONS}/inquire-daily-itemchartprice",
            {
                "FID_COND_MRKT_DIV_CODE": "J",
                "FID_INPUT_ISCD": symbol,
                "FID_INPUT_DATE_1": start,
                "FID_INPUT_DATE_2": end,
                "FID_PERIOD_DIV_CODE": period,  # D | W | M | Y
                "FID_ORG_ADJ_PRC": "0",
            },
            TR_HISTORY,
        )

    async def inquire_index_price(self, index_code: str) -> dict[str, Any]:
        # 💰 시장구분이 "J" 가 아니라 "U" 다. 지수는 종목이 아니다.
        return await self._get(
            f"{QUOTATIONS}/inquire-index-price",
            {"FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": index_code},
            TR_INDEX,
        )

    async def fluctuation(self, market_code: str, sort_code: str) -> dict[str, Any]:
        return await self._get(
            f"{RANKING}/fluctuation",
            {
                "FID_COND_MRKT_DIV_CODE": "J",
                "FID_COND_SCR_DIV_CODE": "20170",
                "FID_INPUT_ISCD": market_code,
                "FID_RANK_SORT_CLS_CODE": sort_code,  # 0 상승 / 1 하락
                # 💰 조회 건수가 아니라 **누적일수**다. 0 이 당일 기준.
                "FID_INPUT_CNT_1": "0",
                "FID_PRC_CLS_CODE": "0",
                "FID_INPUT_PRICE_1": "",
                "FID_INPUT_PRICE_2": "",
                # 💰 최소 거래량 하한. 비우면 유동성 없는 종목이 1위로 올라온다.
                "FID_VOL_CNT": "100000",
                "FID_TRGT_CLS_CODE": "0" * 9,
                "FID_TRGT_EXLS_CLS_CODE": "0" * 10,
                "FID_DIV_CLS_CODE": "0",
                "FID_RSFL_RATE1": "",
                "FID_RSFL_RATE2": "",
            },
            TR_MOVERS,
        )

    async def invest_opbysec(self, symbol: str, start: str, end: str) -> dict[str, Any]:
        return await self._get(
            f"{QUOTATIONS}/invest-opbysec",
            {
                "FID_COND_MRKT_DIV_CODE": "J",
                "FID_COND_SCR_DIV_CODE": "16634",
                "FID_INPUT_ISCD": symbol,
                "FID_DIV_CLS_CODE": "0",
                "FID_INPUT_DATE_1": start,
                "FID_INPUT_DATE_2": end,
            },
            TR_OPINION,
        )


async def get_kis_client(rc: RequestContext) -> KisClient:
    """Mock/실연동 분기. **여기 한 곳뿐이다.**

    💰 tool 당 **한 번만** 부르고 결과를 재사용한다. 부를 때마다 DB·Redis 를
    왕복한다. `create_order_draft` 처럼 KIS 를 여러 번 부르는 tool 은 특히 그렇다.

    Mock 은 인증정보를 만들지 않는다 — 그래야 도커 없이 개발할 수 있다.
    """
    if settings.mcp_mode == "mock":
        return MockKisClient()

    # 지연 import. 최상단에서 하면 app.auth.credentials → app.clients → 이 모듈로
    # 도는 경로가 생기는데, 지금은 app/clients/__init__.py 의 **줄 순서** 덕분에
    # 겨우 성립한다. 그런 함정을 남기지 않는다.
    from app.auth.credentials import load_credentials

    return LiveKisClient(await load_credentials(rc))
