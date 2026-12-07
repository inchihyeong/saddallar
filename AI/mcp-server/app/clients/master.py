"""종목마스터.

KIS 시세 응답에는 **종목명이 없다**(`hts_kor_isnm` 은 실제로 내려오지 않는다).
코드→이름, 이름→코드 모두 이 마스터가 있어야 한다. `search_stock` 이 존재하는
이유이기도 하다.

세 겹이다 — 아래가 위의 안전망이다.

    ① KIS CDN 에서 내려받은 최신 목록     live 기동 직후 + 7일마다 (`start_refresh`)
    ② app/data/stock_master.json         커밋된 스냅샷. ①이 실패해도 이걸로 동작한다
    ③ app/mocks/data/stock_master.json   9종. ②가 없을 때(체크아웃 직후)만. WARNING 이 찍힌다

💰 ①을 기동을 막는 방식으로 하지 않는다. CDN 이 죽으면 종목 목록 하나 때문에 파드가 안
뜨는데, ②가 있으면 며칠 stale 한 목록으로도 충분히 돈다. 그래서 백그라운드 task 다.
반대로 ①이 깨진 파일을 받아 ②를 덮어쓰면 검색이 통째로 죽으므로 `master_source.download`
가 종목 수 하한을 검사한다.

Mock/live 와 무관하다 — 종목 목록은 KIS *API* 호출이 아니라 파일이다. 단, CDN 갱신은 live 에서만.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from app.clients import master_source
from app.config import Settings
from app.mocks import load

logger = logging.getLogger(__name__)

DATA_FILE = Path(__file__).resolve().parents[1] / "data" / "stock_master.json"

# 검색 결과 순위. "삼성전자" 를 치면 삼성전자(ST) 가 KODEX 삼성그룹(EF) 보다 앞이어야 한다.
_GROUP_RANK = {"ST": 0, "FS": 1, "DR": 1, "RT": 2, "EF": 3, "EN": 4}
# 시가총액규모. "삼성" 을 치면 삼성전자(대형)가 삼성공조(소형)보다 앞이어야 한다.
_CAP_RANK = {"1": 0, "2": 1, "3": 2}

Row = dict[str, Any]


class _Table:
    def __init__(self) -> None:
        self.stocks: list[Row] = []
        self.by_symbol: dict[str, Row] = {}
        self.source = "unloaded"

    def replace(self, stocks: list[Row], source: str) -> None:
        self.stocks = stocks
        self.by_symbol = {s["symbol"]: s for s in stocks}
        self.source = source


_table = _Table()


def _ensure_loaded() -> _Table:
    if _table.source == "unloaded":
        if DATA_FILE.exists():
            _table.replace(json.loads(DATA_FILE.read_text(encoding="utf-8"))["stocks"], "snapshot")
        else:
            logger.warning(
                "stock master snapshot missing; falling back to mock fixture",
                extra={"path": str(DATA_FILE)},
            )
            _table.replace(load("stock_master")["stocks"], "mock")
    return _table


def _all() -> list[Row]:
    return _ensure_loaded().stocks


def source() -> str:
    """`snapshot` · `kis` · `mock`. /health 와 테스트가 본다."""
    return _ensure_loaded().source


def lookup(symbol: str) -> Row | None:
    return _ensure_loaded().by_symbol.get(symbol)


def name_of(symbol: str) -> str:
    found = lookup(symbol)
    return found["name"] if found else symbol


def search(query: str, limit: int) -> list[Row]:
    """이름 부분 일치 또는 코드 정확 일치.

    순위: 코드 일치 → 이름 정확 일치 → 이름 시작 → 이름 포함. 같은 단계 안에서는 주권(ST)이
    ETF·ETN 보다 앞, 대형주가 소형주보다 앞, 그다음 이름이 짧은 것. "삼성" 은 삼성전자·
    삼성물산이 삼성공조·KODEX 삼성그룹 보다 앞에 온다. 대소문자는 무시한다 (NAVER · naver).
    """
    q = query.strip()
    if not q:
        return []
    ql = q.lower()

    def rank(s: Row) -> tuple[int, int, int, int, str] | None:
        name = s["name"]
        nl = name.lower()
        if s["symbol"] == q:
            tier = 0
        elif nl == ql:
            tier = 1
        elif nl.startswith(ql):
            tier = 2
        elif ql in nl:
            tier = 3
        else:
            return None
        return (
            tier,
            _GROUP_RANK.get(s.get("group", "ST"), 9),
            _CAP_RANK.get(s.get("cap", ""), 9),
            len(name),
            name,
        )

    ranked = [(r, s) for s in _all() if (r := rank(s)) is not None]
    ranked.sort(key=lambda pair: pair[0])
    # 명세 §3: {symbol, name, market}. group·cap 은 순위용 내부 필드라 내보내지 않는다.
    return [
        {"symbol": s["symbol"], "name": s["name"], "market": s.get("market", "")}
        for _, s in ranked[:limit]
    ]


# --- KIS CDN 갱신 ---------------------------------------------------------


async def refresh_from_kis(fetch_timeout: float = 30) -> bool:
    """KIS 에서 최신 목록을 받아 메모리 테이블을 바꾼다. 실패하면 기존 목록을 그대로 둔다.

    Returns:
        갱신했으면 True. 실패는 WARNING 으로 남기고 False — 예외를 올리지 않는다.
    """
    before = len(_all())
    try:
        stocks = await asyncio.to_thread(master_source.download, fetch_timeout)
    except Exception as exc:  # noqa: BLE001 - 어떤 실패든 기존 목록 유지가 답이다
        logger.warning(
            "stock master refresh failed; keeping current table",
            extra={
                "event": "stock_master_refresh_failed",
                "cause": type(exc).__name__,
                "source": _table.source,
                "count": before,
            },
        )
        return False
    _table.replace(stocks, "kis")
    logger.info(
        "stock master refreshed from KIS",
        extra={"event": "stock_master_refreshed", "count": len(stocks), "before": before},
    )
    return True


async def _refresh_loop(interval_seconds: float) -> None:
    # 기동 직후 한 번, 그 뒤 주기마다. 실패해도 루프는 계속 — 다음 주기에 다시 시도한다.
    while True:
        await refresh_from_kis()
        await asyncio.sleep(interval_seconds)


def start_refresh(settings: Settings) -> asyncio.Task[None] | None:
    """lifespan 이 부른다. live 이고 주기가 0 보다 클 때만 task 를 만든다.

    Mock 모드에서는 받지 않는다 — 도커도 네트워크도 없이 돌아야 하는 게 Mock 의 약속이다.
    """
    if settings.mcp_mode != "live" or settings.stock_master_refresh_days <= 0:
        return None
    interval = settings.stock_master_refresh_days * 86400
    return asyncio.create_task(_refresh_loop(interval), name="stock-master-refresh")
