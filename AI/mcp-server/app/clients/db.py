"""Postgres 리더 — `accounts` 조회.

🔒 **MCP 는 읽기만 한다.** 쓰는 테이블이 없다. 커넥션에 `read_only` 를 걸어
쓰기를 구조적으로 차단한다. 편의상 공용 커넥션을 쓰지 않는다.

스키마는 레포의 Flyway 마이그레이션이 단일 소스다(`database/README`).
**애플리케이션은 DDL 을 실행하지 않는다.**
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import settings

logger = logging.getLogger(__name__)

# 🔒 소유권을 WHERE 로 강제한다. account_id 만으로 조회하지 않는다 —
# LLM 이 제공한 값을 소유권 근거로 삼지 않기 위해서다. user_id 는 헤더에서 온다.
#
# LIMIT 2 인 이유는 아래 fetch_account() 주석 참조.
#
# 💰 **DB 컬럼명 → 내부 이름 매핑은 이 SELECT 한 곳에서만 한다.** 컬럼명은 BE 가
# 정하고 바뀔 수 있다(2026-09-11 에 한 번 바뀌었다). 내부 이름(`AccountRow`,
# `CredentialMeta`)과 **AAD 라벨은 컬럼명과 무관한 우리 상수**라 따라 바뀌지 않는다.
# 여기서 갈라 두면 다음 rename 때도 이 파일만 고친다.
_SELECT_ACCOUNT = """
    SELECT account_id, user_id, ib_id,
           trading_environment, account_product_code,
           encrypted_app_key, encrypted_secret_key, encrypted_account_number,
           encryption_format_version, encryption_key_id
      FROM accounts
     WHERE user_id = %(user_id)s
     ORDER BY account_id
     LIMIT 2
"""

_pool: AsyncConnectionPool | None = None


@dataclass(frozen=True, slots=True)
class AccountRow:
    """`accounts` 한 행. 암호문은 아직 복호화되지 않았다."""

    account_id: int
    user_id: int
    ib_id: int
    environment: str
    acnt_prdt_cd: str
    app_key: bytes
    secret_key: bytes
    cano_enc: bytes
    crypto_version: int
    key_id: str


# 🔒 읽기 전용을 **세션 레벨**로 건다. INSERT·UPDATE·DELETE·DDL 이 서버에서
# 거절되므로, 코드에 실수로 쓰기가 섞여도 DB 가 막아 준다.
#
# 💰 psycopg 의 `read_only` 속성으로는 이걸 못 한다. 그건 psycopg 가 트랜잭션을
# 열 때 `BEGIN READ ONLY` 로 보내는 값인데, **autocommit 이면 psycopg 는 BEGIN 을
# 보내지 않아 조용히 무효가 된다.** 테스트(`test_앱_커넥션으로는_쓰기가_안_된다`)가
# DELETE 를 통과시켜 잡았다. 가드가 꺼진 걸 알려주는 건 이 테스트뿐이니 지우지 말 것.
_READ_ONLY = "SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"


async def _configure(conn: AsyncConnection) -> None:
    """🔒 풀이 커넥션을 만들 때마다 읽기 전용으로 고정한다.

    💰 비동기 커넥션에서는 `conn.autocommit = True` 속성 대입이 안 된다. 서버에
    보낼 게 있어 await 가 필요하다. 속성으로 쓰면 `ProgrammingError` 가 나는데
    그게 풀 초기화 안에서 터져 `PoolTimeout` 으로만 보인다 — 원인이 가려진다.
    """
    await conn.set_autocommit(True)
    await conn.execute(_READ_ONLY)


def _pool_instance() -> AsyncConnectionPool:
    global _pool
    if _pool is None:
        _pool = AsyncConnectionPool(
            settings.database_url,
            min_size=settings.db_pool_min,
            max_size=settings.db_pool_max,
            timeout=settings.db_timeout,
            configure=_configure,
            open=False,
        )
    return _pool


async def open_pool() -> None:
    await _pool_instance().open(wait=True, timeout=settings.db_timeout)


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def _to_bytes(value: Any) -> bytes:
    """💰 psycopg 는 BYTEA 를 memoryview 로 줄 수 있다.

    그리고 이건 **이미 원시 바이트다.** base64 디코딩을 한 번 더 적용하면 깨진다.
    """
    return bytes(value) if value is not None else b""


async def fetch_account(user_id: int) -> AccountRow | None:
    """사용자의 계좌 행을 읽는다. 없으면 None.

    💰 **행이 둘 이상이면 None 을 돌려준다.**

    Flyway V3(2026-09-14)부터 `UNIQUE(user_id)` 가 있어 DB 가 사용자당 1행을 강제한다.
    그래도 이 가드를 **지우지 않는다** — 제약이 마이그레이션에서 빠지거나 다계좌
    전환 때 풀리면 그 순간 조용히 첫 행을 쓰게 되고, 그건 **엉뚱한 계좌로 주문이
    나갈 수 있다**는 뜻이다. 돈이 걸린 경로에서 모호함은 DB 와 코드 양쪽에서 막는다.

    나중에 다계좌를 지원하려면 계좌 선택을 명시적으로 설계해야 한다.
    """
    # row_factory 는 커넥션이 아니라 **커서에** 건다. 풀 kwargs 로 넘기면 타입이
    # 흘러가지 않아 아래 r["..."] 접근이 전부 검사에서 빠진다 — 컬럼 이름 오타가
    # 런타임까지 간다.
    async with _pool_instance().connection() as conn, conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(_SELECT_ACCOUNT, {"user_id": user_id})
        rows = await cur.fetchall()

    if not rows:
        return None
    if len(rows) > 1:
        # 🔒 user_id 만 남긴다. 계좌 식별자·인증정보는 로그에 넣지 않는다.
        logger.error("계좌가 둘 이상이다. 사용자당 1개 규칙이 깨졌다. user_id=%s", user_id)
        return None

    r = rows[0]
    return AccountRow(
        account_id=r["account_id"],
        user_id=r["user_id"],
        ib_id=r["ib_id"],
        environment=r["trading_environment"],
        acnt_prdt_cd=r["account_product_code"],
        app_key=_to_bytes(r["encrypted_app_key"]),
        secret_key=_to_bytes(r["encrypted_secret_key"]),
        cano_enc=_to_bytes(r["encrypted_account_number"]),
        crypto_version=r["encryption_format_version"],
        key_id=r["encryption_key_id"],
    )
