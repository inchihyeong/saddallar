"""구조화 로깅 · traceId 전파 · tool 호출 기록 · 🔒 민감값 마스킹.

한 파일에 넷을 모은 이유는 **마스킹이 빠진 경로를 만들지 않기 위해서다.**
포매터와 필터가 붙은 핸들러가 하나뿐이면 "어디로 찍으면 안 새나"를 따질 일이
없다.

    configure()                진입점에서 한 번. root 핸들러를 우리 것으로 교체
    bind_request(...)          extract_context() 가 부른다 → 이후 모든 로그에 traceId
    register_secrets(...)      load_credentials() 가 부른다 → 그 요청 동안 값이 가려진다
    redact(text)               순수 함수. 테스트가 이걸 직접 두드린다

**출력은 stdout 에 JSON 한 줄씩이다.** 수집기가 Loki 든 ELK 든 상관없다 —
컨테이너 stdout 을 긁어 가는 건 같다. 인프라와 맞출 건 필드 이름뿐이다.

🔒 **요청 인자와 응답 데이터는 로그에 싣지 않는다.** tool 인자에는 종목·수량이,
응답에는 잔고·보유내역이 들어 있다. 디버깅에 필요한 건 "어느 tool 이 얼마나
걸려 어떤 에러코드로 끝났나"지 그 내용이 아니다.
"""

from __future__ import annotations

import contextvars
import datetime as dt
import json
import logging
import re
import sys
import traceback
from typing import Any

from app.config import settings

# 로그 시각은 KST 다. 오프셋을 박아 내보내므로 수집기에서 모호하지 않고,
# 장 운영시간과 바로 대조된다 — 이 서비스의 사고는 대부분 장중에 난다.
KST = dt.timezone(dt.timedelta(hours=9))

# 필드 이름은 헤더 표기(`X-Trace-Id` → `traceId`)를 따른다. BE 가 logback 에서
# 쓰는 이름이 다르면 여기만 고치면 된다 — 다른 파일은 이 이름을 모른다.
FIELD_TRACE_ID = "traceId"
FIELD_USER_ID = "userId"
FIELD_ENV = "env"


# --- 요청 컨텍스트 -------------------------------------------------------
#
# ContextVar 를 쓰는 이유 — traceId 를 인자로 끌고 다니면 어딘가 한 군데는
# 빼먹는다. 빼먹은 줄만 추적에서 빠지는데 그게 하필 에러 로그다.
#
# stateless HTTP 라 요청마다 독립 task 이고, ContextVar 는 요청 경계를 넘지
# 않는다. 사용자 A 의 값이 B 의 로그에 섞이지 않는다.

# 기본값을 `{}` 로 두지 않는다. 가변 객체를 기본값으로 쓰면 모든 컨텍스트가
# **같은 dict 하나를** 공유해서, 누가 제자리 변경을 하면 사용자 A 의 traceId 가
# B 의 로그에 붙는다. 우리는 항상 새 dict 을 set() 하지만 기본값부터 막아 둔다.
_context: contextvars.ContextVar[dict[str, str] | None] = contextvars.ContextVar(
    "log_context", default=None
)
# 💰 비밀값 집합은 **가변 set 하나를 공유한다.** 요청 시작(bind_request)에서 빈
# set 을 만들어 넣고, 이후 등록은 그 set 에 add 한다.
#
# 새 frozenset 을 set() 하는 방식이면 `asyncio.gather` 경계에서 새어 나간다 —
# 자식 task 는 생성 시점의 컨텍스트를 복사하므로, 자식이 등록한 값이 부모와
# 형제에게 보이지 않는다. `create_order_draft` 는 KIS 를 gather 로 병렬 호출하고
# 인증정보를 그 안에서 로드할 수 있어서, 부모가 뒤이어 찍는 에러 로그가 무방비가
# 된다. 그리고 **조용히** 그렇게 된다 — 테스트도 로그도 정상처럼 보인다.
#
# 같은 set 객체를 공유하면 어느 task 에서 등록해도 전부에 보인다. 요청이 끝나면
# 컨텍스트와 함께 사라지므로 전역 누적도 없다. 기본값은 None 이어야 한다 —
# 가변 객체를 기본값으로 두면 **모든 요청이** 하나를 공유해 평문이 쌓인다.
_secrets: contextvars.ContextVar[set[str] | None] = contextvars.ContextVar(
    "log_secrets", default=None
)


def bind_request(*, trace_id: str, user_id: str, env: str) -> None:
    """이후 같은 요청의 모든 로그에 붙는다.

    💰 `MISSING_CONTEXT` 로 떨어지는 요청은 여기 오기 전에 끝나므로 traceId 가
    없다. 헤더 자체가 없으니 어쩔 수 없다 — 그 로그는 logger 이름으로 찾는다.
    """
    _context.set({FIELD_TRACE_ID: trace_id, FIELD_USER_ID: user_id, FIELD_ENV: env})
    # 이 요청이 쓸 비밀값 집합을 여기서 만든다. gather 로 갈라진 task 들이 이
    # 객체를 공유하므로 어디서 등록해도 전부에 반영된다.
    _secrets.set(set())


def register_secrets(*values: str) -> None:
    """🔒 이 요청 동안 로그에서 가려질 값을 등록한다.

    패턴 마스킹이 놓치는 경로를 덮는다. `httpx` 예외는 요청 헤더를 dict repr 로
    끌고 나오는데 포맷이 버전마다 달라 패턴만으로는 못 믿는다. **값을 알고 있으면
    포맷과 무관하게 지울 수 있다.**

    요청 스코프다. 전역 집합에 쌓으면 사용자 수만큼 평문이 프로세스에 남는다.

    💰 `bind_request()` 보다 먼저 불리면 담을 곳이 없어 **조용히 버려진다.**
    그 경로는 키 이름 패턴만 남는다. 요청 밖(기동·개발 스크립트)에서 비밀값을
    찍지 말 것.
    """
    holder = _secrets.get()
    if holder is None:
        return
    # 짧은 값은 등록하지 않는다. 우연히 일치하는 정상 로그를 통째로 지운다.
    # `acnt_prdt_cd` 가 "01" 이라, 등록하면 모든 로그의 01 이 사라진다.
    holder.update(v for v in values if v and len(v) >= 8)


# --- 🔒 마스킹 -----------------------------------------------------------

REDACTED = "***"

# 값이 비밀인 키 이름. `token` 은 넓게 잡는다 — traceId 는 걸리지 않는다.
_SECRET_KEY = (
    r"authorization|appkey|app[-_]?key|appsecret|app[-_]?secret"
    r"|secret[-_]?key|access[-_]?token|token|password|passwd|cano"
)

# 💰 **순서가 중요하다.** Bearer 가 먼저여야 한다.
#
# 키:값 패턴은 값을 공백 앞까지만 먹는다. `authorization: Bearer eyJ...` 에
# 먼저 걸리면 값으로 `Bearer` 만 지우고 **토큰 본문을 그대로 남긴다.** 그러면
# 뒤의 Bearer 패턴은 지울 `Bearer` 가 없어 아무것도 못 한다.
# 테스트(`test_비밀값이_지워진다`)가 이 순서를 못 박고 있다.
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # 키 이름이 붙든 안 붙든 Bearer 뒤는 통째로 지운다
    (re.compile(r"(?i)\bbearer\s+[\w.\-=+/]+"), f"Bearer {REDACTED}"),
    # 'appkey': 'PS...' / appkey=PS... / "secret_key": "..."
    # 값은 따옴표·공백·구분자 앞까지. dict repr 과 헤더 문자열을 둘 다 덮는다.
    (
        re.compile(rf"(?i)\b({_SECRET_KEY})(['\"]?\s*[:=]\s*['\"]?)([^\s'\",;}}\])]+)"),
        rf"\1\2{REDACTED}",
    ),
    # 접속 문자열의 비밀번호 — redis://:pw@host, postgresql://user:pw@host
    (re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)([^:/\s@]*):([^@/\s]+)@"), rf"\1\2:{REDACTED}@"),
)

# 두 겹이 같은 자리에 걸리면 `*** ***` 이 된다(등록 치환이 값을, 패턴이 그 앞의
# `Bearer` 를 지운 경우). 기능엔 문제없지만 읽기 나쁘니 하나로 줄인다.
_REPEATED = re.compile(r"(?:\*\*\*\s*){2,}")


def redact(text: str) -> str:
    """🔒 로그로 나갈 문자열에서 비밀값을 지운다.

    두 겹이다. **등록된 값을 정확히 치환**하고(포맷 무관), 그 다음 **키 이름
    패턴**으로 모르는 값까지 덮는다. 한 겹만으로는 부족하다 — 등록은 복호화
    이후에만 가능하고, 패턴은 포맷이 바뀌면 빗나간다.
    """
    for secret in _secrets.get() or ():
        text = text.replace(secret, REDACTED)
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return _REPEATED.sub(REDACTED, text)


class RedactFilter(logging.Filter):
    """🔒 핸들러 앞에서 레코드를 지운다.

    메시지를 **여기서 미리 포매팅**한다(`getMessage()`). 그래야 `%s` 인자에 들어간
    비밀값도 같이 걸린다 — 포매터까지 미루면 인자가 따로 남아 새는 경로가 생긴다.

    예외 트레이스백도 여기서 만들어 지운다. `exc_text` 를 채워 두면 포매터가
    그걸 재사용하므로 원본이 다시 만들어지지 않는다.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - 인자 개수가 틀린 로그 호출
            message = str(record.msg)
        record.msg = redact(message)
        record.args = None

        if record.exc_info and not record.exc_text:
            record.exc_text = redact("".join(traceback.format_exception(*record.exc_info)))
            record.exc_info = None
        return True


ACCESS_LOGGER = "uvicorn.access"


class QuietAccessFilter(logging.Filter):
    """💰 성공한 접속 로그를 버린다. 실패(4xx/5xx 레벨)는 통과시킨다.

    `/health` 를 k8s 가 probe 3종으로 5초마다 두드린다. 그대로 두면 의미 없는
    `200` 줄이 하루 수만 개 쌓여 실제 신호를 덮는다. 요청 단위로 알아야 할 건
    tool 호출 로그(`app/envelope.py`)가 이미 남긴다 — 엔드포인트가 `/mcp` 하나뿐이라
    접속 로그가 더해 주는 정보가 거의 없다.

    💰 **레벨로는 막을 수 없다.** `uvicorn.Config` 가 `log_level` 인자를 받으면
    `uvicorn.access` 로거에 그 레벨을 **직접 setLevel 한다.** 설정 dict 에 써 둔
    값도, 우리가 미리 건 값도 그 뒤에 덮인다. 필터는 핸들러에 붙으므로 누가
    레벨을 어떻게 바꾸든 살아남는다.

    접속 로그를 다시 보려면 `configure()` 에서 이 필터를 떼면 된다.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return not (record.name == ACCESS_LOGGER and record.levelno < logging.WARNING)


# --- JSON 포매터 ---------------------------------------------------------

# LogRecord 가 원래 갖는 속성. 이걸 빼면 나머지가 extra= 로 들어온 값이다.
#
# `color_message` 는 uvicorn 이 붙인다 — 같은 문장의 ANSI 색상 버전이라
# 이스케이프 코드가 JSON 에 그대로 박힌다. 중복이고 읽기만 나쁘다.
_STANDARD: frozenset[str] = frozenset(
    vars(logging.LogRecord("", 0, "", 0, "", None, None))
) | {"message", "asctime", "taskName", "color_message"}


class JsonFormatter(logging.Formatter):
    """한 줄에 JSON 하나. 줄바꿈은 이스케이프되므로 멀티라인 트레이스백도 한 줄이다."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": dt.datetime.fromtimestamp(record.created, KST).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        # 요청 컨텍스트. 바인딩 전(헤더 누락·기동 중)이면 None 이다.
        payload.update(_context.get() or {})
        # extra= 로 붙인 값 — tool, durationMs, errorCode 등
        for key, value in record.__dict__.items():
            if key not in _STANDARD and not key.startswith("_"):
                payload[key] = value
        if record.exc_text:
            payload["exc"] = record.exc_text

        # ensure_ascii=False — 한글 메시지가 \uXXXX 로 부풀지 않게 한다.
        # default=str — 직렬화 못 하는 값이 로그를 깨뜨리면 안 된다.
        return json.dumps(payload, ensure_ascii=False, default=str)


# --- 설정 ---------------------------------------------------------------


def configure() -> None:
    """root 핸들러를 우리 것으로 **교체한다.**

    💰 MCPServer 가 생성 시점에 root 로거를 이미 설정해 둔다(stderr 텍스트 핸들러).
    그대로 두고 추가하면 같은 줄이 두 번 나가고, 한 줄은 마스킹을 거치지 않는다.
    그래서 더하지 않고 **갈아끼운다.**

    `app/__main__.py` 가 `app.server` import **뒤에** 부른다. 순서가 뒤집히면
    MCPServer 가 우리 핸들러 위에 자기 것을 덮는다.
    """
    _force_utf8_stdout()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactFilter())
    handler.addFilter(QuietAccessFilter())

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(settings.log_level)

    _tame_uvicorn()
    quiet_http_clients()


# 🔒 요청 URL 을 INFO 로 찍는 로거들. KIS 계좌 조회는 CANO 가 **쿼리 파라미터**라
# 그 줄에 계좌번호가 통째로 들어간다. 2026-09-14 실측:
#   httpx  INFO  HTTP Request: GET https://…/inquire-balance?CANO=12345678&… "HTTP/1.1 200 OK"
# 마스킹이 잡긴 했지만 예측 가능한 누출을 그물에 맡기지 않는다. 우리가 남기는
# "KIS 호출" 줄(trId·status·durationMs)이 있어 이 줄은 정보로도 중복이다.
NOISY_HTTP_LOGGERS = ("httpx", "httpcore")


def quiet_http_clients() -> None:
    """🔒 httpx·httpcore 를 WARNING 부터만 받는다.

    레벨을 로거에 직접 건다 — uvicorn 과 달리 이 로거들은 누가 뒤에서 되돌리지
    않는다(2026-09-14 확인). 실패(WARNING 이상)는 그대로 남으므로 연결 오류는 보인다.
    """
    for name in NOISY_HTTP_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def _force_utf8_stdout() -> None:
    """💰 stdout 을 UTF-8 로 고정한다.

    Python 은 stdout 인코딩을 **OS 로캘**에서 가져온다. Windows 한국어 환경은
    cp949 라, `ensure_ascii=False` 로 쓴 한글이 cp949 바이트로 나간다. 그 줄은
    UTF-8 로 못 읽혀서 **수집기가 통째로 버린다** — 한글이 섞인 로그만 사라지고,
    사라졌다는 사실은 로그에 안 남는다.

    운영 컨테이너(리눅스)는 UTF-8 이 기본이라 드러나지 않는다. 로컬에서만 보이는
    차이라 더 늦게 발견된다.

    reconfigure 가 없거나 막힌 스트림(pytest capture 등)이면 조용히 넘어간다 —
    로그 설정이 기동을 깨뜨리면 안 된다.
    """
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except (AttributeError, ValueError, OSError):  # pragma: no cover - 환경 의존
        pass


def _tame_uvicorn() -> None:
    """uvicorn 로그도 같은 JSON 으로 나오게 한다.

    💰 **로거를 직접 고쳐도 되돌려진다.** uvicorn 은 `Config.__init__` 에서
    자기 `LOGGING_CONFIG` 로 `dictConfig` 를 돌려 `uvicorn*` 로거에 자기 핸들러를
    달고 `propagate=False` 로 바꾼다. 그게 `mcp.run()` **안에서** 일어나므로
    우리가 먼저 정리해 둔 건 전부 덮인다.

    `mcp.run()` 은 `log_config` 를 받지 않는다 — `uvicorn.Config` 를 내부에서
    만든다(mcp 2.1.1 `run_streamable_http_async` 확인). 그래서 uvicorn 이 적용할
    **설정 자체를** 미리 비운다. 핸들러가 없고 propagate 면 root 로 흘러온다.

    `disable_existing_loggers` 는 uvicorn 기본값이 False 라 우리 root 핸들러는
    살아남는다.
    """
    import uvicorn.config

    config = uvicorn.config.LOGGING_CONFIG
    config["handlers"] = {}
    for logger_config in config["loggers"].values():
        logger_config["handlers"] = []
        logger_config["propagate"] = True

    # 접속 로그 억제는 레벨로 못 한다 → QuietAccessFilter 를 보라.
