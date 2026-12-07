"""KIS 오류 응답 → 우리 에러코드 매핑.

💰 실연동에서 나온 오분류를 못 박는다. `httpx.Response` 를 직접 만들어 `_parse`
만 두드리므로 네트워크도 서버도 필요 없다.
"""

import httpx
import pytest

from app.auth.credentials import KisCredentials
from app.clients import kis
from app.clients.kis import LiveKisClient
from app.envelope import ErrorCode, ToolError

CRED = KisCredentials(
    app_key="a" * 36,
    app_secret="b" * 180,
    cano="12345678",
    acnt_prdt_cd="01",
    access_token="c" * 350,
    environment="real",
)


def parse(status: int, body: dict) -> dict:
    client = LiveKisClient(CRED)
    response = httpx.Response(status_code=status, json=body, request=httpx.Request("GET", "https://kis.test/x"))
    return client._parse(response, "TTTC8434R")


# --- 레이트리밋 ---------------------------------------------------------


@pytest.mark.parametrize("msg_cd", ["EGW00201", "EGW00215", "EGW00133"])
def test_레이트리밋_코드는_전부_RATE_LIMITED다(msg_cd: str) -> None:
    """💰 KIS 는 같은 "초당 거래건수 초과"를 여러 코드로 보낸다.

    EGW00215 는 2026-09-18 실연동에서 inquire-balance 2연타로 실측했다. 하나만
    보고 있으면 나머지가 UPSTREAM_ERROR 로 새어 사용자에게 "증권사 시스템 문제"로
    보이고, 잠시 후 다시 하라는 안내가 나가지 않는다.
    """
    with pytest.raises(ToolError) as e:
        parse(500, {"rt_cd": "1", "msg_cd": msg_cd, "msg1": "초당 거래건수를 초과하였습니다."})
    assert e.value.code is ErrorCode.RATE_LIMITED


def test_레이트리밋은_상태코드보다_먼저_판정된다() -> None:
    """💰 500 이라 상태 코드를 먼저 보면 UPSTREAM_ERROR 로 굳는다. 순서가 의미를 바꾼다."""
    with pytest.raises(ToolError) as e:
        parse(500, {"rt_cd": "1", "msg_cd": "EGW00215"})
    assert e.value.code is not ErrorCode.UPSTREAM_ERROR


# --- 나머지 매핑이 안 무너졌는지 ----------------------------------------


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, ErrorCode.AUTH_EXPIRED),
        (403, ErrorCode.AUTH_FAILED),
        (500, ErrorCode.UPSTREAM_ERROR),
    ],
)
def test_상태코드_매핑(status: int, expected: ErrorCode) -> None:
    with pytest.raises(ToolError) as e:
        parse(status, {"rt_cd": "1", "msg_cd": "OPSP0001"})
    assert e.value.code is expected


def test_정상응답은_본문을_그대로_준다() -> None:
    body = {"rt_cd": "0", "msg_cd": "KIOK0510", "output1": [{"pdno": "005930"}]}
    assert parse(200, body) == body


# --- 레이트리밋 재시도 ---------------------------------------------------

OK_BODY = {"rt_cd": "0", "msg_cd": "KIOK0510", "output1": []}
RATE_BODY = {"rt_cd": "1", "msg_cd": "EGW00215", "msg1": "초당 거래건수 초과"}


def scripted(*responses: tuple[int, dict]) -> tuple[httpx.AsyncClient, list[int]]:
    """정해진 순서대로 응답하는 클라이언트와 호출 횟수 카운터를 준다."""
    calls = [0]

    def handler(_: httpx.Request) -> httpx.Response:
        status, body = responses[min(calls[0], len(responses) - 1)]
        calls[0] += 1
        return httpx.Response(status_code=status, json=body)

    transport = httpx.MockTransport(handler)
    return httpx.AsyncClient(transport=transport, base_url="https://kis.test"), calls


async def get_with(
    monkeypatch: pytest.MonkeyPatch, *responses: tuple[int, dict]
) -> tuple[object, list[int]]:
    client, calls = scripted(*responses)
    monkeypatch.setattr(kis, "_http", client)
    try:
        return await LiveKisClient(CRED)._get("/x", {}, "TTTC8434R"), calls
    finally:
        await client.aclose()


async def test_레이트리밋이면_한_번_다시_부른다(monkeypatch: pytest.MonkeyPatch) -> None:
    """💰 실측 근거 — 실패 후 즉시 재시도가 성공했다. 간격 제어로는 안 줄어든다."""
    body, calls = await get_with(monkeypatch, (500, RATE_BODY), (200, OK_BODY))

    assert body == OK_BODY
    assert calls[0] == 2


async def test_재시도는_한_번뿐이다(monkeypatch: pytest.MonkeyPatch) -> None:
    """💰 계속 두드리면 진짜 초당 제한일 때 상황을 악화시키고 예산(agent 8초)도 넘긴다."""
    with pytest.raises(ToolError) as e:
        await get_with(monkeypatch, (500, RATE_BODY))

    assert e.value.code is ErrorCode.RATE_LIMITED


async def test_레이트리밋이_아니면_재시도하지_않는다(monkeypatch: pytest.MonkeyPatch) -> None:
    """🔒 401 을 다시 부르면 만료된 토큰으로 한 번 더 KIS 를 때릴 뿐이다."""
    client, calls = scripted((401, {"msg_cd": "EGW00123"}), (200, OK_BODY))
    monkeypatch.setattr(kis, "_http", client)
    try:
        with pytest.raises(ToolError) as e:
            await LiveKisClient(CRED)._get("/x", {}, "TTTC8434R")
    finally:
        await client.aclose()

    assert e.value.code is ErrorCode.AUTH_EXPIRED
    assert calls[0] == 1, "재시도하면 안 된다"
