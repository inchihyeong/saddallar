"""DB·Redis 리더 통합 테스트.

로컬 Postgres·Redis 에 실제로 붙는다. 안 떠 있으면 **건너뛴다** — 도커 없이도
`uv run pytest` 가 통과해야 한다.

    cd infra/database-local && docker compose up -d

💰 **KIS 를 부르지 않는다.** 여기서 검증하는 건 조회·복호화·권한이지 시세가 아니다.
🔒 쓰는 키·평문은 전부 공개 테스트 값이다.
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.auth.context import RequestContext
from app.auth.credentials import load_credentials
from app.auth.crypto import CredentialMeta, build_aad, key_env_name
from app.clients import db, token_store
from app.config import settings
from app.envelope import ErrorCode, ToolError

VECTORS = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "crypto" / "interop_vectors.json").read_text(
        encoding="utf-8"
    )
)
KEY = base64.b64decode(VECTORS["key_base64"])

PLAIN = {
    "app_key": "PSxxxxxxTESTAPPKEY0001",
    "secret_key": "TESTSECRET/+abcdef==",
    "cano_enc": "01234567",
}


def _encrypt(meta: CredentialMeta, field: str, text: str) -> bytes:
    """💰 운영과 같이 매번 새 난수 IV 를 쓴다. 고정 IV 는 벡터 픽스처 전용이다."""
    iv = os.urandom(12)
    return iv + AESGCM(KEY).encrypt(iv, text.encode(), build_aad(meta, field))


async def _reachable() -> bool:
    try:
        await db.open_pool()
        await token_store._redis().ping()
    except Exception:
        return False
    return True


@pytest_asyncio.fixture
async def wired(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[dict[str, Any]]:
    """계좌 1건과 토큰을 심고, 끝나면 지운다."""
    monkeypatch.setattr(settings, "mcp_mode", "live")
    monkeypatch.setenv(key_env_name(VECTORS["key_id"]), VECTORS["key_base64"])

    if not await _reachable():
        await db.close_pool()
        await token_store.close()
        pytest.skip("로컬 Postgres/Redis 가 없다. docker compose up -d")

    # 심는 건 테스트 전용 쓰기 커넥션이다. 앱 커넥션은 읽기 전용이라 못 쓴다.
    import psycopg

    async with await psycopg.AsyncConnection.connect(settings.database_url) as w:
        await w.execute("TRUNCATE accounts, users, ibs RESTART IDENTITY CASCADE")
        # V2 부터 ib_code NOT NULL. 기본값이 없어 빠뜨리면 여기서 죽는다.
        await w.execute("INSERT INTO ibs (ib_name, ib_code) VALUES ('한국투자', 'KIS')")
        await w.execute(
            "INSERT INTO users (provider, provider_user_id, user_name, created_at, updated_at)"
            " VALUES ('kakao','it-1','테스터', now(), now())"
        )
        cur = await w.execute("SELECT user_id FROM users LIMIT 1")
        row = await cur.fetchone()
        assert row is not None
        user_id = row[0]
        cur = await w.execute("SELECT ib_id FROM ibs LIMIT 1")
        row = await cur.fetchone()
        assert row is not None
        ib_id = row[0]

        meta = CredentialMeta(
            user_id=user_id,
            ib_id=ib_id,
            environment="demo",
            acnt_prdt_cd="01",
            key_id=VECTORS["key_id"],
            crypto_version=1,
        )
        cur = await w.execute(
            "INSERT INTO accounts (user_id, ib_id, trading_environment, account_product_code,"
            " encrypted_app_key, encrypted_secret_key, encrypted_account_number,"
            " encryption_format_version, encryption_key_id, created_at, updated_at)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s, now(), now())"
            " RETURNING account_id",
            (
                user_id,
                ib_id,
                meta.environment,
                meta.acnt_prdt_cd,
                _encrypt(meta, "app_key", PLAIN["app_key"]),
                _encrypt(meta, "secret_key", PLAIN["secret_key"]),
                _encrypt(meta, "cano_enc", PLAIN["cano_enc"]),
                1,
                meta.key_id,
            ),
        )
        row = await cur.fetchone()
        assert row is not None
        account_id = row[0]
        await w.commit()

    r = token_store._redis()
    # 💰 두 env 키를 **미리** 지운다. 로컬 개발용 시더(infra/seed_credentials.py)가
    # 같은 키 공간에 실전 토큰을 심어 두는데, 그게 남아 있으면 아래 테스트가
    # "real 에는 토큰이 없다"는 전제를 잃는다. 테스트가 환경에 따라 갈리면 안 된다.
    token_keys = [
        token_store.token_key(env, user_id, account_id) for env in ("real", "demo")
    ]
    await r.delete(*token_keys, token_store.KILLSWITCH_KEY)
    await r.set(token_store.token_key("demo", user_id, account_id), "TEST-ACCESS-TOKEN", ex=60)

    yield {"user_id": user_id, "ib_id": ib_id, "account_id": account_id, "meta": meta}

    await r.delete(*token_keys, token_store.KILLSWITCH_KEY)
    async with await psycopg.AsyncConnection.connect(settings.database_url) as w:
        await w.execute("TRUNCATE accounts, users, ibs RESTART IDENTITY CASCADE")
        await w.commit()
    await db.close_pool()
    await token_store.close()


def ctx(user_id: int, env: str = "demo") -> RequestContext:
    return RequestContext(user_id=str(user_id), env=env, trace_id="it")  # type: ignore[arg-type]


# --- 정상 경로 -----------------------------------------------------------


async def test_조회에서_복호화까지_왕복한다(wired: dict) -> None:
    cred = await load_credentials(ctx(wired["user_id"]))

    assert cred.app_key == PLAIN["app_key"]
    assert cred.app_secret == PLAIN["secret_key"]
    assert cred.cano == PLAIN["cano_enc"]
    assert cred.acnt_prdt_cd == "01"
    assert cred.access_token == "TEST-ACCESS-TOKEN"
    assert cred.environment == "demo"


def test_repr_에_자격증명이_찍히지_않는다() -> None:
    """🔒 예외·로그에 이 객체가 섞이는 경로가 하나만 있어도 앱키가 통째로 나간다."""
    from app.auth.credentials import KisCredentials

    cred = KisCredentials(
        app_key="SECRET-APPKEY",
        app_secret="SECRET-SECRET",
        cano="01234567",
        acnt_prdt_cd="01",
        access_token="SECRET-TOKEN",
        environment="demo",
    )
    text = f"{cred!r} {cred}"
    for secret in ("SECRET-APPKEY", "SECRET-SECRET", "SECRET-TOKEN", "01234567"):
        assert secret not in text


# --- 🔒 권한 -------------------------------------------------------------


async def test_타인_user_id_로는_조회되지_않는다(wired: dict) -> None:
    """🔒 소유권을 WHERE 로 강제한다. 계좌 존재 여부도 노출하지 않는다."""
    with pytest.raises(ToolError) as e:
        await load_credentials(ctx(wired["user_id"] + 999))
    assert e.value.code is ErrorCode.AUTH_FAILED


@pytest.mark.parametrize("bad", ["", "abc", "0", "-1", "1; DROP TABLE accounts"])
async def test_잘못된_user_id_형식(bad: str, wired: dict) -> None:
    """형식이 틀리면 DB 를 부르지 않는다."""
    with pytest.raises(ToolError) as e:
        await load_credentials(RequestContext(user_id=bad, env="demo", trace_id="it"))
    assert e.value.code is ErrorCode.AUTH_FAILED


async def test_환경이_다르면_AUTH_FAILED(wired: dict) -> None:
    """💰 계좌는 demo 인데 요청이 real 이다.

    그냥 두면 토큰 MISS 로 AUTH_EXPIRED 가 나는데, 그건 "만료됐다"는 뜻이라
    Java 가 갱신 후 재시도한다. 갱신해도 될 리가 없어 같은 실패를 반복한다.
    """
    with pytest.raises(ToolError) as e:
        await load_credentials(ctx(wired["user_id"], env="real"))
    assert e.value.code is ErrorCode.AUTH_FAILED


# --- 🔒 읽기 전용 --------------------------------------------------------


async def test_앱_커넥션으로는_쓰기가_안_된다(wired: dict) -> None:
    """🔒 코드에 실수로 쓰기가 섞여도 DB 가 막아 준다."""
    import psycopg

    async with db._pool_instance().connection() as conn:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            await conn.execute("DELETE FROM accounts")


# --- 토큰 ---------------------------------------------------------------


async def test_토큰이_없으면_AUTH_EXPIRED(wired: dict) -> None:
    """Java 가 갱신 후 1회 재시도한다. MCP 는 발급할 수 없다."""
    await token_store._redis().delete(
        token_store.token_key("demo", wired["user_id"], wired["account_id"])
    )
    with pytest.raises(ToolError) as e:
        await load_credentials(ctx(wired["user_id"]))
    assert e.value.code is ErrorCode.AUTH_EXPIRED


async def test_토큰_키는_환경별로_갈린다(wired: dict) -> None:
    """💰 실전 토큰을 모의 요청에 쓰는 사고를 키 레벨에서 막는다.

    🔒 **토큰 값을 단정문에 넣지 않는다.** pytest 는 실패 시 비교 대상을 그대로
    메시지에 찍는다. `assert token is None` 이 실패하면 **실제 토큰이 터미널·CI
    로그에 통째로 남는다.** 한 번 실제로 그렇게 샜다. bool 로 좁혀서 단정한다.
    """
    assert token_store.token_key("real", 1, 1) != token_store.token_key("demo", 1, 1)
    # 💰 BE 확정 형식과 글자 단위로 같아야 한다. 다르면 모든 조회가 MISS 다.
    assert token_store.token_key("real", 7, 3) == "kis:token:real:7:3"

    uid, aid = wired["user_id"], wired["account_id"]
    has_real = await token_store.get_access_token("real", uid, aid) is not None
    has_demo = await token_store.get_access_token("demo", uid, aid) is not None
    assert has_real is False, "real 키에 토큰이 있다. 시더가 심은 게 남아 있는가?"
    assert has_demo is True


# --- 💰 킬스위치 ---------------------------------------------------------


async def test_킬스위치는_끄는_것만_가능하다(wired: dict) -> None:
    r = token_store._redis()

    await r.delete(token_store.KILLSWITCH_KEY)
    assert await token_store.is_trading_killed() is False, "키가 없으면 환경변수를 따른다"

    await r.set(token_store.KILLSWITCH_KEY, "false")
    assert await token_store.is_trading_killed() is True

    # 💰 Redis 에 무엇을 써도 가드가 **열리지는** 않는다
    for value in ("true", "TRUE", "1", "yes", "enabled", ""):
        await r.set(token_store.KILLSWITCH_KEY, value)
        assert await token_store.is_trading_killed() is False, value
