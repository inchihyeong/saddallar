"""요청 컨텍스트 추출.

**`userId` 는 tool 파라미터가 아니라 헤더로 받는다.** LLM이 조작할 수 있는 값을
인증에 쓰지 않는다.

원본은 Java가 MQ 메시지 payload 에 실어 보낸 값이고, agent-server 컨슈머가
꺼내 MCP 호출 헤더로 옮긴다. (Java→agent-server 는 HTTP가 아니라 MQ라 헤더가 없다.)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from mcp.server.mcpserver import Context

from app.envelope import ErrorCode, ToolError
from app.observability import bind_request

HEADER_USER_ID = "x-user-id"
HEADER_ENV = "x-env"
HEADER_TRACE_ID = "x-trace-id"

# `real`(실전) / `demo`(모의). KIS 공식 표기를 따른다.
#
# 2026-09-08 에 `prod`/`vps` 에서 바꿨다. `vps` 는 우리끼리 쓰던 약어라 KIS 문서를
# 보는 사람에게 의미가 통하지 않았고, 무엇보다 **암복호화 AAD 에 이 값이 들어간다.**
# 표기가 어긋나면 복호화가 실패하는데 신호가 `InvalidTag` 하나뿐이라 원인을 못 찾는다.
Env = Literal["real", "demo"]
VALID_ENVS: frozenset[str] = frozenset({"real", "demo"})


@dataclass(frozen=True, slots=True)
class RequestContext:
    user_id: str
    env: Env
    trace_id: str


def extract_context(ctx: Context) -> RequestContext:
    """헤더에서 컨텍스트를 꺼낸다. 누락·오류 시 `MISSING_CONTEXT`.

    stdio 트랜스포트는 헤더가 없어 `ctx.headers` 가 None 이다. 우리는
    Streamable HTTP 만 쓰므로 그 경우도 누락으로 처리한다.
    """
    raw = ctx.headers or {}
    # HTTP 헤더는 대소문자를 구분하지 않는다. 트랜스포트가 무엇을 주든 맞춘다.
    headers = {k.lower(): v for k, v in raw.items()}

    missing = [
        name
        for name in (HEADER_USER_ID, HEADER_ENV, HEADER_TRACE_ID)
        if not headers.get(name, "").strip()
    ]
    if missing:
        raise ToolError(
            ErrorCode.MISSING_CONTEXT,
            f"요청에 필수 정보가 없습니다: {', '.join(missing)}",
        )

    env = headers[HEADER_ENV].strip().lower()
    if env not in VALID_ENVS:
        raise ToolError(
            ErrorCode.MISSING_CONTEXT,
            f"알 수 없는 실행 환경입니다: {env}",
        )

    rc = RequestContext(
        user_id=headers[HEADER_USER_ID].strip(),
        env=env,  # type: ignore[arg-type]  # VALID_ENVS 로 좁혔다
        trace_id=headers[HEADER_TRACE_ID].strip(),
    )

    # 로그 추적을 여기에 묶는 이유 — **모든 tool 이 첫 줄에서 이 함수를 부른다.**
    # tool 마다 따로 걸면 새 tool 에서 빼먹고, 빼먹은 요청만 추적에서 사라진다.
    bind_request(trace_id=rc.trace_id, user_id=rc.user_id, env=rc.env)
    return rc
