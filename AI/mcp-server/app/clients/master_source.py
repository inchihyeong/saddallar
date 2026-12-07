"""KIS 종목마스터 원본(kospi_code.mst · kosdaq_code.mst) 내려받기·파싱.

`master.py`(서버 기동·주기 갱신)와 `scripts/fetch_stock_master.py`(스냅샷 커밋) 둘이 같은
코드를 쓴다. 파싱 규칙이 두 곳에 있으면 한쪽만 고쳐져 스냅샷과 런타임이 다른 목록을 본다.

stdlib 만 쓴다 — 스크립트가 의존성 없이 돌아야 해서.

파일 형식 (KIS open-api 샘플 `kis_kospi_code_mst.py` 기준, cp949 고정폭):
    [단축코드 9][표준코드 12][한글명 …][고정폭 꼬리 227(KOSPI) / 221(KOSDAQ)]
    꼬리 첫 2자 = 그룹코드. ST 주권 · EF ETF · EN ETN · RT 리츠 · FS 외국주권 · BC 수익증권 · …
    꼬리 3번째 1자 = 시가총액규모. 1 대형 · 2 중형 · 3 소형 · 그 외 미분류. 검색 순위에 쓴다.
💰 샘플 코드는 `for row in f` 로 읽어 줄 끝 개행을 꼬리 길이(228/222)에 포함시킨다. 개행을 떼고
읽으면 1자 짧다. 한 자 틀리면 그룹코드가 ' S' 처럼 밀려 전부 미분류가 된다.
"""

from __future__ import annotations

import io
import urllib.request
import zipfile
from typing import Any

SOURCES: tuple[tuple[str, str, int], ...] = (
    # (시장, URL, 꼬리 길이 — 개행 제외)
    ("KOSPI", "https://new.real.download.dws.co.kr/common/master/kospi_code.mst.zip", 227),
    ("KOSDAQ", "https://new.real.download.dws.co.kr/common/master/kosdaq_code.mst.zip", 221),
)

# 수익증권(BC · 펀드)은 뺀다. "한투한미핵심성장포커스1(A)" 같은 이름이 검색을 어지럽히고
# 주문 대상도 아니다.
EXCLUDE_GROUPS = frozenset({"BC"})

# 두 시장 합쳐 4천 종목대다. 이보다 훨씬 적으면 파일이 깨졌거나 파싱이 어긋난 것이다 —
# 그걸로 정상 목록을 덮어쓰면 검색이 통째로 죽는다.
MIN_EXPECTED_ROWS = 3000

Row = dict[str, Any]


def fetch(url: str, timeout: float = 30) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as res:
        blob = res.read()
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        return z.read(z.namelist()[0]).decode("cp949")


def parse(text: str, market: str, tail: int) -> list[Row]:
    rows: list[Row] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        head, rest = line[:-tail], line[-tail:]
        symbol, name, group, cap = head[:9].strip(), head[21:].strip(), rest[:2], rest[2:3]
        if not symbol or not name or group in EXCLUDE_GROUPS:
            continue
        rows.append({"symbol": symbol, "name": name, "market": market, "group": group, "cap": cap})
    return rows


def download(timeout: float = 30) -> list[Row]:
    """두 시장을 내려받아 합친다. 동기 함수 — 서버에서는 `asyncio.to_thread` 로 감싼다.

    Raises:
        ValueError: 종목 수가 `MIN_EXPECTED_ROWS` 미만. 깨진 파일로 덮어쓰지 않기 위해서다.
        OSError·zipfile.BadZipFile: 네트워크·압축 오류. 호출자가 잡아 기존 목록을 유지한다.
    """
    stocks: list[Row] = []
    for market, url, tail in SOURCES:
        stocks.extend(parse(fetch(url, timeout), market, tail))
    if len(stocks) < MIN_EXPECTED_ROWS:
        raise ValueError(f"종목마스터가 너무 적다: {len(stocks)} < {MIN_EXPECTED_ROWS}")
    stocks.sort(key=lambda s: s["symbol"])
    return stocks
