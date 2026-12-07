"""구조화 로깅과 🔒 마스킹.

**마스킹 테스트가 이 파일의 본론이다.** 실패 로그를 제대로 남기려면 예외 원문을
남겨야 하는데, 그 원문이 바로 앱키가 새는 경로다. 마스킹이 빠지면 "실패 로그를
열심히 남길수록 앱키가 새는" 구조가 된다.

💰 앱키가 샌 건 **나갔다는 사실조차 알 수 없다.** 그래서 불변조건 8을 코드
리뷰가 아니라 테스트로 지킨다.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
from collections.abc import Callable

import pytest

from app.envelope import ErrorCode, ToolError, tool_envelope
from app.observability import logging as obs


def isolated[T](fn: Callable[[], T]) -> T:
    """ContextVar 변경을 이 호출 안에만 가둔다.

    등록된 비밀값이 테스트 사이로 새면 뒤 테스트가 이유 없이 통과한다.
    """
    return contextvars.copy_context().run(fn)


def in_request[T](fn: Callable[[], T]) -> T:
    """요청 안에서 실행한다. `register_secrets` 는 bind_request 뒤에만 담긴다."""

    def wrapped() -> T:
        obs.bind_request(trace_id="t", user_id="1", env="real")
        return fn()

    return isolated(wrapped)


# --- 🔒 패턴 마스킹 ------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "leaked"),
    [
        # httpx 예외가 요청 헤더를 dict repr 로 끌고 나오는 경로
        ("{'appkey': 'PSabcdefghij0123456789', 'tr_id': 'FHKST01010100'}", "PSabcdefghij"),
        ('{"appsecret": "SeCrEt/+abcdef=="}', "SeCrEt"),
        ("headers={'authorization': 'Bearer eyJhbGciOi.payload.sig'}", "eyJhbGciOi"),
        # 키 이름 없이 단독으로 나오는 토큰
        ("Authorization: Bearer eyJhbGciOi.payload.sig", "eyJhbGciOi"),
        # 접속 문자열의 비밀번호
        ("redis://:test1234@127.0.0.1:6379/0", "test1234"),
        ("postgresql://testuser:test1234@127.0.0.1:5432/db", "test1234"),
        # = 구분자와 대문자 키
        ("APPKEY=PSabcdefghij0123456789", "PSabcdefghij"),
        ("access_token: 'abcdefghijklmnop'", "abcdefghijklmnop"),
    ],
)
def test_비밀값이_지워진다(raw: str, leaked: str) -> None:
    out = obs.redact(raw)
    assert leaked not in out
    assert obs.REDACTED in out


def test_비밀이_아닌_값은_살아남는다() -> None:
    """💰 과하게 지우면 로그가 무의미해진다. 추적에 필요한 값은 남아야 한다."""
    raw = "traceId=abc-123 tool=get_stock_quote symbol=005930 durationMs=42 errorCode=MARKET_CLOSED"
    assert obs.redact(raw) == raw


def test_호스트는_남고_비밀번호만_지워진다() -> None:
    """장애 분석에 호스트·포트·DB 이름은 필요하다. 지우는 건 비밀번호뿐이다."""
    out = obs.redact("postgresql://testuser:test1234@127.0.0.1:5432/four_dollars_test")
    assert "127.0.0.1:5432" in out
    assert "four_dollars_test" in out
    assert "testuser" in out
    assert "test1234" not in out


def test_마스크가_겹쳐도_하나로_보인다() -> None:
    """등록 치환과 패턴이 같은 자리에 걸리는 경우. 기능이 아니라 가독성 문제다."""

    def scenario() -> str:
        obs.register_secrets("REALTOKEN-abcdefgh")
        return obs.redact("{'authorization': 'Bearer REALTOKEN-abcdefgh'}")

    out = in_request(scenario)
    assert "REALTOKEN" not in out
    assert "*** ***" not in out


# --- 🔒 등록 기반 마스킹 -------------------------------------------------


def test_등록한_값은_포맷과_무관하게_지워진다() -> None:
    """🔒 패턴이 놓치는 경로를 덮는다.

    💰 `httpx` 예외의 repr 포맷은 버전마다 다르다. 키 이름 없이 값만 노출되는
    형태가 있어 패턴만으로는 막을 수 없다. 값을 알고 있으면 포맷과 무관하다.
    """

    def scenario() -> str:
        obs.register_secrets("PSrealappkey0123456789", "REALTOKEN-abcdefgh")
        return obs.redact("알 수 없는 포맷 PSrealappkey0123456789 … REALTOKEN-abcdefgh")

    out = in_request(scenario)
    assert "PSrealappkey" not in out
    assert "REALTOKEN" not in out


def test_짧은_값은_등록되지_않는다() -> None:
    """💰 8자 미만을 등록하면 우연히 일치하는 정상 로그가 통째로 지워진다.

    `acnt_prdt_cd` 가 `"01"` 이라, 이걸 등록하면 모든 로그의 `01` 이 사라진다.
    """

    def scenario() -> str:
        obs.register_secrets("01", "005930")
        return obs.redact("symbol=005930 prdt=01")

    assert in_request(scenario) == "symbol=005930 prdt=01"


def test_등록은_요청_밖으로_새지_않는다() -> None:
    """🔒 사용자 A 의 앱키가 B 의 요청 처리에 남아 있으면 안 된다.

    전역 집합에 쌓으면 사용자 수만큼 평문이 프로세스에 남는다. 요청 스코프여야
    한다 — 이 테스트가 그 경계를 못 박는다.
    """

    def scenario() -> None:
        obs.register_secrets("PSuserAappkey01234567")

    in_request(scenario)
    assert "PSuserAappkey01234567" in obs.redact("PSuserAappkey01234567")


def test_바인딩_전_등록은_조용히_버려진다() -> None:
    """💰 담을 곳이 없으면 버린다. 여기서 죽으면 기동이 깨진다.

    요청 밖(기동·개발 스크립트)에서 비밀값을 찍으면 키 이름 패턴만 남는다는
    뜻이다. 그 경로를 만들지 말 것.
    """

    def scenario() -> str:
        obs.register_secrets("PSnoholder0123456789")  # bind_request 없이
        return obs.redact("값: PSnoholder0123456789")

    assert "PSnoholder0123456789" in isolated(scenario)


# --- 핸들러 통합 ---------------------------------------------------------


def capture(logger_name: str) -> tuple[logging.Logger, list[str]]:
    """`configure()` 와 **같은 구성**의 핸들러를 붙이고 출력 문자열을 모은다.

    root 를 건드리지 않는다. 테스트가 서로의 로그를 삼키면 안 된다.
    """
    lines: list[str] = []

    class Sink(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(self.format(record))

    handler = Sink()
    handler.setFormatter(obs.JsonFormatter())
    handler.addFilter(obs.RedactFilter())

    lg = logging.getLogger(logger_name)
    lg.handlers.clear()
    lg.addHandler(handler)
    lg.setLevel(logging.DEBUG)
    lg.propagate = False
    return lg, lines


def test_한_줄에_JSON_하나() -> None:
    lg, lines = capture("test.obs.basic")
    lg.info("조회 완료")

    assert len(lines) == 1
    assert "\n" not in lines[0], "줄바꿈이 섞이면 수집기가 한 줄을 두 건으로 읽는다"
    payload = json.loads(lines[0])
    assert payload["msg"] == "조회 완료"
    assert payload["level"] == "INFO"
    assert payload["logger"] == "test.obs.basic"
    assert payload["ts"].endswith("+09:00"), "KST 오프셋이 박혀 있어야 시각이 모호하지 않다"


def test_한글이_이스케이프되지_않는다() -> None:
    """`\\uXXXX` 로 부풀면 사람이 읽을 수 없고 용량도 늘어난다."""
    lg, lines = capture("test.obs.hangul")
    lg.warning("장 운영 시간이 아닙니다")
    assert "장 운영 시간이 아닙니다" in lines[0]


def test_traceId_가_모든_줄에_붙는다() -> None:
    def scenario() -> dict:
        lg, lines = capture("test.obs.trace")
        obs.bind_request(trace_id="tr-1", user_id="7", env="real")
        lg.warning("무슨 일")
        return json.loads(lines[0])

    payload = isolated(scenario)
    assert payload["traceId"] == "tr-1"
    assert payload["userId"] == "7"
    assert payload["env"] == "real"


def test_바인딩_전이면_traceId_없이_나간다() -> None:
    """💰 헤더가 없는 요청(`MISSING_CONTEXT`)도 로그는 남아야 한다.

    여기서 죽거나 침묵하면 "헤더를 안 보냈다"는 사실 자체를 볼 수 없다.
    """
    lg, lines = capture("test.obs.unbound")
    lg.error("헤더 없음")
    payload = json.loads(lines[0])
    assert "traceId" not in payload
    assert payload["msg"] == "헤더 없음"


def test_extra_가_필드로_올라간다() -> None:
    lg, lines = capture("test.obs.extra")
    lg.info("tool 완료", extra={"tool": "get_stock_quote", "durationMs": 12.3})
    payload = json.loads(lines[0])
    assert payload["tool"] == "get_stock_quote"
    assert payload["durationMs"] == 12.3


def test_직렬화_못하는_값이_로그를_깨뜨리지_않는다() -> None:
    """💰 로그가 예외를 던지면 그 줄만 사라지는 게 아니라 호출부가 깨진다."""
    lg, lines = capture("test.obs.weird")
    lg.info("객체", extra={"obj": object()})
    assert json.loads(lines[0])["obj"].startswith("<object")


def test_uvicorn_의_color_message_는_버린다() -> None:
    """같은 문장의 ANSI 색상 버전이다. 이스케이프 코드가 JSON 에 박힌다."""
    lg, lines = capture("test.obs.color")
    lg.info("Started server process", extra={"color_message": "Started \x1b[36m%d\x1b[0m"})
    payload = json.loads(lines[0])
    assert "color_message" not in payload
    assert "\x1b" not in lines[0]


def test_성공한_접속_로그는_버리고_실패는_남긴다() -> None:
    """💰 `/health` probe 가 5초마다 3번씩 들어온다. 그대로 두면 실제 신호를 덮는다.

    레벨로는 막을 수 없다 — `uvicorn.Config` 가 `uvicorn.access` 로거에 레벨을
    직접 setLevel 해서 우리가 건 값을 덮는다. 그래서 핸들러 필터로 막는다.
    """
    kept: list[str] = []

    class Sink(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            kept.append(self.format(record))

    handler = Sink()
    handler.setFormatter(obs.JsonFormatter())
    handler.addFilter(obs.QuietAccessFilter())

    access = logging.getLogger(obs.ACCESS_LOGGER)
    access.handlers.clear()
    access.addHandler(handler)
    access.setLevel(logging.INFO)  # uvicorn 이 강제하는 상태를 재현한다
    access.propagate = False

    access.info('127.0.0.1 - "GET /health HTTP/1.1" 200')
    assert kept == [], "probe 로그는 버려야 한다"

    access.warning('127.0.0.1 - "POST /mcp HTTP/1.1" 500')
    assert len(kept) == 1, "실패는 남아야 한다"
    assert "500" in kept[0]


def test_다른_로거의_INFO_는_영향받지_않는다() -> None:
    """💰 필터가 접속 로그만 집는지 확인한다. 넓게 잡으면 tool 로그가 사라진다."""
    lg, lines = capture("test.obs.notaccess")
    lg.addFilter(obs.QuietAccessFilter())
    lg.info("tool 완료")
    assert len(lines) == 1


# --- 🔒 예외 경로 --------------------------------------------------------


def test_트레이스백의_비밀값도_지워진다() -> None:
    """🔒 가장 위험한 경로다.

    `httpx` 예외는 요청 헤더를 메시지에 끌고 나온다. 실패 원인을 남기려면 이걸
    남겨야 하는데, 그 안에 앱키와 토큰이 통째로 들어 있다.
    """

    def scenario() -> str:
        lg, lines = capture("test.obs.exc")
        obs.register_secrets("PSrealappkey0123456789")
        try:
            raise RuntimeError(
                "Request failed headers={'appkey': 'PSrealappkey0123456789',"
                " 'authorization': 'Bearer REALTOKEN-abcdefgh'}"
            )
        except RuntimeError:
            lg.exception("KIS 호출 실패")
        return lines[0]

    line = isolated(scenario)
    for secret in ("PSrealappkey0123456789", "REALTOKEN-abcdefgh"):
        assert secret not in line
    payload = json.loads(line)
    assert "RuntimeError" in payload["exc"], "원인은 남아야 한다. 지우는 건 값뿐이다"


def test_포매팅_인자에_담긴_비밀값도_지워진다() -> None:
    """💰 `logger.info("%s", secret)` 경로.

    포매팅을 포매터까지 미루면 인자가 `record.args` 에 따로 남아 마스킹을
    빠져나간다. 그래서 필터에서 먼저 포매팅한다.
    """
    lg, lines = capture("test.obs.args")
    lg.info("토큰 %s 로 호출", "Bearer eyJhbGciOi.payload.sig")
    assert "eyJhbGciOi" not in lines[0]
    assert obs.REDACTED in lines[0]


# --- 💰 asyncio.gather 경계 ----------------------------------------------
#
# `create_order_draft` 는 KIS 를 gather 로 병렬 호출한다. 인증정보를 자식 task
# 안에서 로드하면, 등록이 자식 컨텍스트에만 남아 부모·형제 로그가 무방비가 된다.
# 그리고 **조용히** 그렇게 된다 — 테스트도 로그도 정상처럼 보인다.
#
# 가변 set 을 공유해서 구조로 막았다. 아래 셋이 그걸 못 박는다.


async def test_자식_task가_등록하면_부모도_가려진다() -> None:
    """🔒 등록 위치가 부모든 자식이든 결과가 같아야 한다."""
    secret = "PSchildregistered0123"

    async def scenario() -> str:
        obs.bind_request(trace_id="t", user_id="1", env="real")

        async def child() -> None:
            obs.register_secrets(secret)

        await asyncio.gather(child())
        return obs.redact(f"부모에서: {secret}")

    out = await scenario()
    assert secret not in out


async def test_형제_task_사이에도_전파된다() -> None:
    """🔒 한 task 가 등록하고 다른 task 가 로그를 찍는 경우."""
    secret = "PSsiblingregistered01"

    async def scenario() -> str:
        obs.bind_request(trace_id="t", user_id="1", env="real")

        async def register() -> None:
            obs.register_secrets(secret)

        async def log_it() -> str:
            await asyncio.sleep(0.01)
            return obs.redact(f"형제에서: {secret}")

        return (await asyncio.gather(register(), log_it()))[1]

    assert secret not in await scenario()


async def test_부모가_등록하면_자식도_가려진다() -> None:
    secret = "PSparentregistered012"

    async def scenario() -> str:
        obs.bind_request(trace_id="t", user_id="1", env="real")
        obs.register_secrets(secret)

        async def child() -> str:
            return obs.redact(f"자식에서: {secret}")

        return (await asyncio.gather(child()))[0]

    assert secret not in await scenario()


def test_httpx_요청_로그는_INFO에서_나가지_않는다() -> None:
    """🔒 httpx 는 요청 URL 을 INFO 로 찍는다. KIS 계좌 조회는 CANO 가 쿼리 파라미터라
    그 줄에 계좌번호가 들어간다. 2026-09-14 실측으로 잡았다 — 마스킹이 막긴 했지만
    예측 가능한 누출을 그물에 맡기지 않는다.
    """
    obs.quiet_http_clients()
    for name in obs.NOISY_HTTP_LOGGERS:
        lg = logging.getLogger(name)
        assert not lg.isEnabledFor(logging.INFO), name
        assert lg.isEnabledFor(logging.WARNING), f"{name}: 실패는 남아야 한다"


# --- tool 호출 기록 -----------------------------------------------------


async def test_성공한_tool이_기록된다(caplog: pytest.LogCaptureFixture) -> None:
    @tool_envelope
    async def sample_tool() -> dict:
        return {"a": 1}

    with caplog.at_level(logging.INFO, logger="app.envelope"):
        assert await sample_tool() == {"ok": True, "data": {"a": 1}}

    record = next(r for r in caplog.records if getattr(r, "tool", None) == "sample_tool")
    assert record.ok is True  # type: ignore[attr-defined]
    assert record.durationMs >= 0  # type: ignore[attr-defined]


async def test_실패한_tool은_에러코드와_함께_WARNING(caplog: pytest.LogCaptureFixture) -> None:
    """💰 실패 이유가 곧 에러코드다. 이 필드로 집계한다."""

    @tool_envelope
    async def failing_tool() -> dict:
        raise ToolError(ErrorCode.MARKET_CLOSED)

    with caplog.at_level(logging.INFO, logger="app.envelope"):
        await failing_tool()

    record = next(r for r in caplog.records if getattr(r, "tool", None) == "failing_tool")
    assert record.levelno == logging.WARNING, "장 마감은 정상 흐름이라 ERROR 가 아니다"
    assert record.errorCode == "MARKET_CLOSED"  # type: ignore[attr-defined]


async def test_예상못한_예외는_ERROR_와_INTERNAL_둘로_남는다(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """원인(트레이스백)과 결과(소요시간·코드)를 나눈다.

    ERROR 한 줄만 보면 얼마나 걸렸는지 모르고, WARNING 한 줄만 보면 왜 INTERNAL
    인지 모른다.
    """

    @tool_envelope
    async def broken_tool() -> dict:
        raise RuntimeError("무언가 깨졌다")

    with caplog.at_level(logging.INFO, logger="app.envelope"):
        assert (await broken_tool())["error"]["code"] == "INTERNAL"

    rows = [r for r in caplog.records if getattr(r, "tool", None) == "broken_tool"]
    levels = {r.levelno for r in rows}
    assert levels == {logging.ERROR, logging.WARNING}
    assert any(r.exc_info for r in rows), "원인을 찾을 트레이스백이 있어야 한다"


async def test_tool_인자와_응답은_로그에_없다(caplog: pytest.LogCaptureFixture) -> None:
    """🔒 인자에 종목·수량이, 응답에 잔고가 들어 있다. 로그는 채팅 기록이 아니다."""

    @tool_envelope
    async def balance_tool(symbol: str) -> dict:
        return {"cash": 123456789}

    with caplog.at_level(logging.INFO, logger="app.envelope"):
        await balance_tool("005930")

    text = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "005930" not in text
    assert "123456789" not in text
