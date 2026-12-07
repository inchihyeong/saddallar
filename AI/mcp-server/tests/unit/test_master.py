"""종목마스터 — 전 종목 로딩과 검색 순위.

`app/data/stock_master.json` 은 KIS 종목마스터 원본에서 만든 것이라 실제 종목으로 단정한다.
"""

from app.clients import master


def test_전_종목이_실려_있다() -> None:
    """Mock 픽스처 9종이 아니라 KIS 마스터다. 이게 깨지면 search_stock 이 거의 다 빈 결과다."""
    assert len(master._all()) > 4000
    assert master.DATA_FILE.exists()


def test_코드로_이름을_찾는다() -> None:
    assert master.name_of("005930") == "삼성전자"
    assert master.name_of("012800") == "대창"
    assert master.name_of("247540") == "에코프로비엠"  # KOSDAQ


def test_모르는_코드는_코드를_그대로_돌려준다() -> None:
    """이름 자리가 비면 LLM 이 지어낸다. 코드라도 보이는 게 낫다."""
    assert master.name_of("999999") == "999999"


def test_정확한_이름이_맨_앞이다() -> None:
    hits = master.search("삼성전자", 5)
    assert hits[0] == {"symbol": "005930", "name": "삼성전자", "market": "KOSPI"}
    # 우선주·ETF 는 뒤에 온다
    assert "삼성전자우" in [h["name"] for h in hits[1:]]


def test_부분_검색은_주권이_ETF_보다_앞이다() -> None:
    """"삼성" 을 치면 삼성전자·삼성SDI 가 KODEX 삼성그룹 ETF 보다 앞이어야 한다."""
    names = [h["name"] for h in master.search("삼성", 10)]
    assert "삼성전자" in names
    assert not any("KODEX" in n or "TIGER" in n for n in names), "ETF 가 주권보다 앞에 왔다"


def test_코드_검색도_된다() -> None:
    assert master.search("012800", 5)[0]["name"] == "대창"


def test_대소문자를_무시한다() -> None:
    assert master.search("naver", 3)[0]["name"] == "NAVER"


def test_결과_형식은_명세_그대로다() -> None:
    """{symbol, name, market}. group 같은 내부 필드가 새면 LLM 컨텍스트가 커진다."""
    for hit in master.search("카카오", 5):
        assert set(hit) == {"symbol", "name", "market"}


def test_빈_검색어는_빈_결과다() -> None:
    assert master.search("   ", 5) == []


def test_limit_을_지킨다() -> None:
    assert len(master.search("우", 3)) == 3  # 우선주가 수백 개 걸린다


# --- KIS CDN 갱신 ---------------------------------------------------------

import asyncio  # noqa: E402

import pytest  # noqa: E402

from app.clients import master_source  # noqa: E402
from app.config import Settings  # noqa: E402


@pytest.fixture
def restore_table():
    """테스트가 바꾼 메모리 테이블을 되돌린다. 안 그러면 다음 테스트가 가짜 목록을 본다."""
    saved = (master._table.stocks, master._table.by_symbol, master._table.source)
    yield
    master._table.stocks, master._table.by_symbol, master._table.source = saved


async def test_갱신_성공하면_새_목록으로_바뀐다(
    monkeypatch: pytest.MonkeyPatch, restore_table: None
) -> None:
    fake = [{"symbol": "999990", "name": "새로상장", "market": "KOSDAQ", "group": "ST", "cap": "3"}]
    monkeypatch.setattr(master_source, "download", lambda timeout=30: fake)

    assert await master.refresh_from_kis() is True

    assert master.source() == "kis"
    assert master.name_of("999990") == "새로상장"
    assert master.search("새로", 3)[0]["symbol"] == "999990"


async def test_갱신_실패하면_기존_목록을_유지한다(
    monkeypatch: pytest.MonkeyPatch, restore_table: None
) -> None:
    """💰 CDN 이 죽어도 검색은 살아 있어야 한다. 예외를 올리지도 않는다."""
    before = master.name_of("005930")

    def boom(timeout: float = 30) -> list:
        raise OSError("cdn down")

    monkeypatch.setattr(master_source, "download", boom)

    assert await master.refresh_from_kis() is False
    assert master.name_of("005930") == before
    assert master.source() == "snapshot"


def test_종목_수가_너무_적으면_download_가_거절한다(monkeypatch: pytest.MonkeyPatch) -> None:
    """깨진 파일로 정상 목록을 덮어쓰면 검색이 통째로 죽는다."""
    monkeypatch.setattr(master_source, "fetch", lambda url, timeout=30: "")
    with pytest.raises(ValueError):
        master_source.download()


def test_mock_모드는_갱신_task_를_만들지_않는다() -> None:
    assert master.start_refresh(Settings(mcp_mode="mock")) is None


def test_주기_0_이면_live_여도_받지_않는다() -> None:
    assert master.start_refresh(Settings(mcp_mode="live", stock_master_refresh_days=0)) is None


async def test_live_는_task_를_만들고_기동_직후_한_번_받는다(
    monkeypatch: pytest.MonkeyPatch, restore_table: None
) -> None:
    calls: list[int] = []

    def fake_download(timeout: float = 30) -> list:
        calls.append(1)
        return [{"symbol": "000001", "name": "x", "market": "KOSPI", "group": "ST", "cap": "1"}]

    monkeypatch.setattr(master_source, "download", fake_download)
    task = master.start_refresh(Settings(mcp_mode="live", stock_master_refresh_days=7))
    assert task is not None
    try:
        await asyncio.sleep(0.05)  # 첫 갱신이 돌 시간
        assert calls == [1]
        assert master.source() == "kis"
    finally:
        task.cancel()
