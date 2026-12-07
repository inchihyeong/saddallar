"""KIS 인증정보 복호화 — AES-256-GCM.

Java 가 앱키·시크릿·계좌번호를 암호화해 DB 에 넣고, MCP 가 읽어서 복호화한다.
규약은 `kis-credential-encryption-spec-v1.md` 다.

    저장 형식:  IV(12) || Ciphertext || Tag(16)   — BYTEA 원시 바이트, Base64 아님
    AAD:        kis-credentials|1|{user_id}|{ib_id}|{environment}|{acnt_prdt_cd}|{key_id}|{field}

**AAD 에 `account_id` 를 넣지 않는다 (2026-09-08 결정).** 넣으면 암호화 시점에
행 ID 가 필요해서 Java 가 `nextval()` + `OVERRIDING SYSTEM VALUE` 로 ID 를 미리
잡아야 하고, 평범한 JPA `save()` 를 못 쓴다. 담당자가 습관대로 짜면 AAD 가 어긋나는데
그 실패가 `InvalidTag` 하나로만 나타난다.

빼면서 잃는 건 **같은 user+ib+environment+acnt_prdt_cd 인 두 행 사이의 바꿔치기**
방어뿐이다. DB 쓰기 권한이 이미 있어야 가능하고, 그 조합이 겹치는 계좌를 한 사용자가
둘 등록하는 것도 흔치 않다.

**MCP 는 복호화만 한다.** 다만 AES 는 대칭키라 같은 키를 가진 프로세스를 암호학적으로
"복호화만 가능"하게 만들 수는 없다. 이 모듈에 암호화 함수를 두지 않는 것은 코드 규율이다.
(테스트 벡터 생성기만 예외이고 그건 `scripts/` 에 따로 있다.)

🔒 **복호화된 평문을 로그·예외 메시지·트레이싱에 남기지 않는다.** 아래 예외들은
어느 것도 평문이나 키를 담지 않는다. GCM 은 실패 이유를 알려주지 않으므로 —
키가 틀려도, IV 가 틀려도, AAD 가 틀려도, 변조돼도 전부 같은 `InvalidTag` 다 —
원인을 추측해 메시지에 적지도 않는다.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
from dataclasses import dataclass
from typing import Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

IV_LEN: Final = 12
TAG_LEN: Final = 16
KEY_LEN: Final = 32
OVERHEAD: Final = IV_LEN + TAG_LEN  # 암호문 길이 = 평문 바이트 + 28

# 현재 지원하는 암호화 포맷 버전. 키 버전(key_id)과는 별개다.
SUPPORTED_CRYPTO_VERSIONS: Final = frozenset({1})

AAD_PREFIX: Final = "kis-credentials"
AAD_VERSION: Final = "1"

# 💰 AAD 의 마지막 자리(field)는 **DB 컬럼명이 아니라 프로토콜 상수다.** 역할은
# 도메인 분리 — 앱키 암호문을 시크릿 자리에 바꿔 끼우는 걸 막는다. 셋이 서로
# 다르기만 하면 되고, 값이 컬럼명과 같았던 건 우연이었다.
#
# 2026-09-11 에 BE 가 컬럼을 encrypted_app_key 등으로 바꿨지만 이 라벨은 그대로다.
# 따라 바꾸면 인터옵 벡터·Java 구현·기존 암호문이 전부 무효가 되고, **다음 rename
# 때 또 깨진다.** 컬럼명 ↔ 내부 이름 매핑은 app/clients/db.py 의 SELECT 한 곳이다.
FIELDS: Final = frozenset({"app_key", "secret_key", "cano_enc"})

# key_id 는 v1, v2 … 형식만 허용한다. "V1", "v01", 공백은 거부한다.
# 환경변수 이름을 만드는 데 쓰이므로 형식을 좁혀 두는 게 안전하다.
_KEY_ID_RE: Final = re.compile(r"^v[1-9][0-9]{0,30}$")
_KEY_ENV_PREFIX: Final = "APPKEY_ENC_KEY_"


class CryptoError(Exception):
    """복호화 경로의 실패. 평문·키를 담지 않는다.

    `code` 는 진단용 내부 분류이며 MCP 표준 에러코드가 아니다. tool 경계에서는
    전부 `AUTH_FAILED` 로 바뀐다 — 호출자에게 세부 암호학적 원인을 노출하지 않는다.
    """

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        super().__init__(f"{code}: {detail}" if detail else code)


@dataclass(frozen=True, slots=True)
class CredentialMeta:
    """AAD 를 재구성하는 데 필요한 값. DB 행의 메타데이터에서 온다.

    AAD 는 **저장하지 않고 매번 재구성한다.** 저장해 두면 암호문과 함께 옮겨져
    바꿔치기를 못 잡는다.

    `account_id` 는 일부러 없다 — 모듈 docstring 참조.
    """

    user_id: int
    ib_id: int
    environment: str  # "real" | "demo"
    acnt_prdt_cd: str  # ASCII 2자리
    key_id: str
    crypto_version: int = 1


def build_aad(meta: CredentialMeta, field: str) -> bytes:
    """AAD 문자열을 만든다. 양쪽 구현이 **바이트까지 같아야** 한다.

    💰 이 함수가 AAD 규약의 유일한 정의다. 규약이 바뀌면 여기만 고친다.
    호출자가 문자열을 직접 조립하면 조용히 어긋난다.
    """
    if field not in FIELDS:
        raise CryptoError("CIPHERTEXT_FORMAT_INVALID", f"알 수 없는 필드: {field!r}")
    if meta.environment not in ("real", "demo"):
        raise CryptoError("CIPHERTEXT_FORMAT_INVALID", "environment 는 real|demo")
    if not re.fullmatch(r"[0-9]{2}", meta.acnt_prdt_cd):
        raise CryptoError("CIPHERTEXT_FORMAT_INVALID", "acnt_prdt_cd 는 숫자 2자리")
    for name, value in (("user_id", meta.user_id), ("ib_id", meta.ib_id)):
        # 부호·콤마·선행 0 없는 양의 정수여야 한다. bool 은 int 의 하위형이라 따로 막는다.
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise CryptoError("CIPHERTEXT_FORMAT_INVALID", f"{name} 는 양의 정수")

    validate_key_id(meta.key_id)
    parts = (
        AAD_PREFIX,
        AAD_VERSION,
        str(meta.user_id),
        str(meta.ib_id),
        meta.environment,
        meta.acnt_prdt_cd,
        meta.key_id,
        field,
    )
    return "|".join(parts).encode("utf-8")


def validate_key_id(key_id: str) -> str:
    if not _KEY_ID_RE.fullmatch(key_id or ""):
        raise CryptoError("KEY_NOT_FOUND", "key_id 형식이 올바르지 않습니다")
    return key_id


def key_env_name(key_id: str) -> str:
    """`v1` → `APPKEY_ENC_KEY_V1`.

    `str.upper()` 는 로케일에 영향받지 않는다(Java 는 `Locale.ROOT` 를 명시해야 한다).
    """
    return _KEY_ENV_PREFIX + validate_key_id(key_id).upper()


def load_key(key_id: str) -> bytes:
    """`key_id` 에 해당하는 32바이트 키를 환경변수에서 읽는다.

    🔒 없는 `key_id` 면 즉시 실패한다. **다른 키를 차례로 시도하지 않는다** —
    그렇게 하면 오라클이 되고, 실패 시간이 키 개수에 비례해 정보를 흘린다.
    """
    raw = os.environ.get(key_env_name(key_id))
    if not raw:
        raise CryptoError("KEY_NOT_FOUND", "설정된 암호화 키가 없습니다")

    try:
        key = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CryptoError("KEY_CONFIG_INVALID", "키가 올바른 Base64 가 아닙니다") from exc

    # 패딩 생략·줄바꿈·비표준 표현을 거부한다. 디코딩만으로는 이것들이 통과한다.
    if base64.b64encode(key).decode() != raw.strip():
        raise CryptoError("KEY_CONFIG_INVALID", "키가 표준 Base64 표현이 아닙니다")
    if len(key) != KEY_LEN:
        raise CryptoError("KEY_CONFIG_INVALID", f"키는 {KEY_LEN}바이트여야 합니다")
    return key


def split(stored: bytes) -> tuple[bytes, bytes]:
    """저장 바이트를 (IV, 암호문+태그) 로 나눈다.

    ⚠️ 길이 검사는 **인증 태그 검증을 대체하지 않는다.** 형식이 명백히 틀린 입력을
    복호화에 넘기지 않으려는 사전 검사일 뿐이다.
    """
    if not isinstance(stored, bytes | bytearray | memoryview):
        raise CryptoError("CIPHERTEXT_FORMAT_INVALID", "bytes 가 아닙니다")
    data = bytes(stored)  # psycopg 가 memoryview 를 줄 수 있다
    if len(data) < OVERHEAD:
        raise CryptoError("CIPHERTEXT_FORMAT_INVALID", "암호문이 너무 짧습니다")
    return data[:IV_LEN], data[IV_LEN:]


def decrypt(stored: bytes, meta: CredentialMeta, field: str) -> str:
    """저장된 암호문을 복호화해 평문 문자열을 돌려준다.

    🔒 실패는 전부 `CryptoError` 이고 평문·키·AAD 를 담지 않는다.
    🔒 인증 실패 시 **AAD 를 빼거나 바꿔서 재시도하지 않는다.**
    """
    if meta.crypto_version not in SUPPORTED_CRYPTO_VERSIONS:
        raise CryptoError("CRYPTO_VERSION_UNSUPPORTED", str(meta.crypto_version))

    aad = build_aad(meta, field)
    iv, ct_and_tag = split(stored)
    key = load_key(meta.key_id)

    try:
        plaintext = AESGCM(key).decrypt(iv, ct_and_tag, aad)
    except InvalidTag as exc:
        # 💰 키·IV·AAD 오류와 실제 변조를 구분할 수 없다. "DB 변조"로 단정하지 않는다.
        raise CryptoError("CREDENTIAL_INTEGRITY_FAILED") from exc

    try:
        # strict UTF-8. 잘못된 바이트를 대체문자로 숨기면 그대로 KIS 로 나간다.
        return plaintext.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CryptoError("CREDENTIAL_PLAINTEXT_INVALID") from exc
