"""Redis 리더 — KIS access token 과 킬스위치.

🔒 **MCP 는 읽기만 한다.** 쓰는 키가 하나도 없다.

    kis:token:{environment}:{userId}:{accountId}   토큰 문자열. 값에 JSON 을 쓰지 않는다
    trading:enabled                                "false" 면 차단. 없으면 환경변수를 따른다

**키에 accountId 가 있는 이유 (BE 확정, 2026-09-14)** — KIS 토큰은 사용자가 아니라
**앱키 쌍에** 묶여 있고, 앱키는 계좌 행마다 있다. 토큰의 진짜 주인은 계좌다. 지금은
`UNIQUE(user_id)` 라 사용자와 1:1 이지만 다계좌가 되면 userId 만으로는 못 가린다.

🔒 accountId 는 **헤더나 tool 인자가 아니라 DB 행에서 온다.** `X-User-Id` 로 계좌
행을 먼저 읽고 그 `account_id` 로 키를 만든다. LLM 이 만질 수 있는 값이 인증 경로에
들어가지 않는다 (불변조건 1).

**값을 문자열로 두는 이유** — MCP 는 만료 시각을 쓸 일이 없다. Redis 에 있으면
유효하고 없으면 `AUTH_EXPIRED` 다. 만료 판단이 두 곳에 있으면 어긋난다.

**TTL 을 KIS 만료보다 짧게 잡는 이유(쓰는 쪽 규약)** — "Redis 엔 있는데 KIS 가
거절하는" 구간을 없앤다. 그 구간에서는 `AUTH_EXPIRED` 가 아니라 `AUTH_FAILED` 가
나서 Java 가 재시도를 하지 않는다.

**키에 environment 를 넣는 이유** — 계좌가 하나여도 실전 토큰을 모의 요청에 쓰는
사고를 키 레벨에서 막는다.

🔒 **토큰을 Redis 안에서 암호화하지 않는다 (2026-09-10 결정).** 토큰을 읽는
프로세스가 AES 키를 이미 갖고 있어, 암호화는 "Redis 만 털리고 앱 환경변수는 안
털린" 경우에만 효과가 있다. 그 경로는 루프백 바인딩과 `requirepass` 로 막는다.
반면 암호화하면 Java 가 토큰도 암호화해야 하고 AAD 를 새로 설계해야 한다 —
DB 행처럼 묶을 메타데이터가 없다.
"""

from __future__ import annotations

import logging

from redis.asyncio import Redis

from app.config import settings

logger = logging.getLogger(__name__)

KILLSWITCH_KEY = "trading:enabled"

_client: Redis | None = None


def _redis() -> Redis:
    global _client
    if _client is None:
        _client = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_timeout=settings.redis_timeout,
            socket_connect_timeout=settings.redis_timeout,
        )
    return _client


async def close() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def token_key(environment: str, user_id: int, account_id: int) -> str:
    """💰 Java 가 쓰는 키와 **글자 단위로** 같아야 한다. 다르면 모든 조회가 MISS 라
    전부 AUTH_EXPIRED 가 되고, Java 는 "만료됐다"고 믿고 갱신·재시도를 반복한다.
    """
    return f"kis:token:{environment}:{user_id}:{account_id}"


def _text(value: object) -> str:
    """Redis 값을 문자열로 정리한다. 값이 없거나 str 이 아니면 빈 문자열.

    💰 `decode_responses=True` 라 str 이 와야 한다. bytes 가 오면 설정이 틀린
    것인데, 그대로 비교하면 `b"false" == "false"` 가 False 라 **킬스위치가 조용히
    무효가 된다.** 빈 값으로 떨어뜨려 환경변수 가드로 넘긴다.
    """
    return value.strip() if isinstance(value, str) else ""


async def get_access_token(environment: str, user_id: int, account_id: int) -> str | None:
    """KIS access token. 없으면 None → 호출부가 `AUTH_EXPIRED` 로 바꾼다.

    🔒 토큰 값을 로그에 남기지 않는다. 24시간 유효하고 주문까지 낼 수 있다.
    """
    value = await _redis().get(token_key(environment, user_id, account_id))
    return _text(value) or None


async def is_trading_killed() -> bool:
    """💰 Redis 킬스위치. **끄는 것만 가능하다.**

    `"false"` 일 때만 True(차단)를 돌려준다. 키가 없거나 Redis 가 죽어 있으면
    False 를 돌려주고, 호출부는 환경변수 `TRADING_ENABLED` 를 따른다.

    **Redis 에 무엇을 써도 가드가 열리지는 않는다.** 사고 시
    `redis-cli SET trading:enabled false` 한 줄로 멈추는 게 목적이지,
    Redis 가 가드를 켜고 끄는 권한을 갖는 게 아니다.
    """
    try:
        value = await _redis().get(KILLSWITCH_KEY)
    except Exception:
        # Redis 장애가 주문을 여는 쪽으로 작동하면 안 된다. 여기서 True 를
        # 돌려주면 "Redis 가 죽으면 전 주문 차단"이 되어 과하고, False 를
        # 돌려줘도 환경변수 킬스위치가 그대로 살아 있다.
        logger.warning("킬스위치 조회 실패. 환경변수 설정을 따른다", exc_info=False)
        return False
    return _text(value).lower() == "false"
