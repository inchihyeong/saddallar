"""KIS 호출에 필요한 인증 재료를 만든다.

`accounts` 조회 → 환경 확인 → 복호화 → 토큰 조회를 한 곳으로 묶는다.
tool 은 이 모듈만 부르면 되고 DB·Redis·암복호화를 각각 알 필요가 없다.

🔒 **반환값은 평문 자격증명이다.** 로그·예외·트레이싱·tool 응답 어디에도
싣지 않는다. `httpx` 예외에 요청 헤더가 딸려 나오는 경로를 특히 조심한다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.auth.context import RequestContext
from app.auth.crypto import CredentialMeta, CryptoError, decrypt
from app.clients import db, token_store
from app.envelope import ErrorCode, ToolError
from app.observability import register_secrets

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class KisCredentials:
    """KIS 요청에 그대로 실리는 값들. 전부 평문이다."""

    app_key: str
    app_secret: str
    cano: str  # 계좌번호 앞 8자리
    acnt_prdt_cd: str  # 뒤 2자리
    access_token: str
    environment: str  # real | demo

    def __repr__(self) -> str:  # pragma: no cover - 방어적
        """🔒 실수로 로그·예외에 찍혀도 값이 새지 않게 한다.

        dataclass 기본 repr 은 필드를 전부 펼친다. 예외 메시지에 이 객체가
        섞이는 경로가 한 군데만 있어도 앱키가 통째로 나간다.
        """
        return f"KisCredentials(environment={self.environment!r}, ...)"


async def load_credentials(rc: RequestContext) -> KisCredentials:
    """헤더 컨텍스트로 KIS 인증 재료를 만든다.

    실패는 전부 `AUTH_FAILED` 또는 `AUTH_EXPIRED` 다. 어느 것도 계좌 존재
    여부나 암호학적 원인을 호출자에게 알려주지 않는다.
    """
    user_id = _as_user_id(rc.user_id)
    row = await db.fetch_account(user_id)

    # 🔒 미등록 사용자와 타인 계좌 요청을 같은 응답으로 처리한다.
    # 계좌가 있는지 없는지를 응답으로 구분할 수 있으면 그 자체가 정보다.
    if row is None:
        raise ToolError(ErrorCode.AUTH_FAILED)

    # 💰 환경 불일치를 여기서 끊는다.
    #
    # 그냥 두면 토큰 조회가 MISS 나서 AUTH_EXPIRED 가 되는데, 그건 "토큰이
    # 만료됐다"는 뜻이라 Java 가 갱신 후 재시도한다. 갱신해도 될 리가 없으므로
    # 같은 실패를 반복한다. 원인과 다른 에러를 내면 안 된다.
    if row.environment != rc.env:
        logger.error(
            "요청 환경과 계좌 환경이 다르다. account=%s request=%s", row.environment, rc.env
        )
        raise ToolError(ErrorCode.AUTH_FAILED)

    meta = CredentialMeta(
        user_id=row.user_id,
        ib_id=row.ib_id,
        environment=row.environment,
        acnt_prdt_cd=row.acnt_prdt_cd,
        key_id=row.key_id,
        crypto_version=row.crypto_version,
    )

    try:
        app_key = decrypt(row.app_key, meta, "app_key")
        app_secret = decrypt(row.secret_key, meta, "secret_key")
        cano = decrypt(row.cano_enc, meta, "cano_enc")
        # 🔒 평문이 생긴 **즉시** 등록한다. 아래 검증이나 KIS 호출에서 예외가 나면
        # 트레이스백에 이 값이 딸려 나올 수 있는데, 등록이 늦으면 그 줄을 못 막는다.
        register_secrets(app_key, app_secret, cano)
    except CryptoError as e:
        # 🔒 code 만 남긴다. 평문·키·AAD 는 CryptoError 가 애초에 담지 않는다.
        logger.error("인증정보 복호화 실패: %s", e.code)
        raise ToolError(ErrorCode.AUTH_FAILED) from e

    # 복호화 결과가 형식을 지키는지 본다. 여기까지 왔으면 인증 태그는 통과한
    # 상태라 변조는 아니고, 등록 시점에 잘못 들어간 값이다.
    if not (len(cano) == 8 and cano.isdigit()):
        logger.error("복호화된 계좌번호 형식이 올바르지 않다")
        raise ToolError(ErrorCode.AUTH_FAILED)

    # account_id 는 방금 읽은 DB 행에서 온다. 헤더·tool 인자가 아니다.
    token = await token_store.get_access_token(row.environment, row.user_id, row.account_id)
    if not token:
        # Java 가 갱신 후 1회 재시도한다. MCP 는 토큰을 발급할 수 없다.
        raise ToolError(ErrorCode.AUTH_EXPIRED)
    # 🔒 토큰도 24시간 유효하고 주문까지 낼 수 있다. 앱키와 같은 취급.
    register_secrets(token)

    return KisCredentials(
        app_key=app_key,
        app_secret=app_secret,
        cano=cano,
        acnt_prdt_cd=row.acnt_prdt_cd,
        access_token=token,
        environment=row.environment,
    )


def _as_user_id(raw: str) -> int:
    """헤더의 `X-User-Id` 를 정수로. 형식이 틀리면 DB 를 부르지 않는다."""
    try:
        value = int(raw)
    except (TypeError, ValueError) as e:
        raise ToolError(ErrorCode.AUTH_FAILED) from e
    if value <= 0:
        raise ToolError(ErrorCode.AUTH_FAILED)
    return value
