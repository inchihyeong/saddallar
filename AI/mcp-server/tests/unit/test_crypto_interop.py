"""KIS 인증정보 복호화 인터옵 검증.

`kis-credential-encryption-spec-v1.md` §12 의 벡터를 그대로 쓴다. Java 는 같은
벡터로 양방향(복호화 + 재암호화 바이트 일치)을 확인하면 구현이 맞춰진다.

🔒 여기 쓰이는 키·평문은 전부 공개 테스트 값이다. 실제 발급값이 아니다.
"""

import base64
import json
import os
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.auth.crypto import (
    CredentialMeta,
    CryptoError,
    build_aad,
    decrypt,
    key_env_name,
    load_key,
    split,
)

VECTORS = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "crypto" / "interop_vectors.json").read_text(
        encoding="utf-8"
    )
)
KEY = base64.b64decode(VECTORS["key_base64"])
ALL_FIELDS = [v["field"] for v in VECTORS["vectors"]]


@pytest.fixture(autouse=True)
def _key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """테스트 키를 환경변수에 넣는다. 실제 키는 어디에도 없다."""
    monkeypatch.setenv(key_env_name(VECTORS["key_id"]), VECTORS["key_base64"])


def meta(**over: object) -> CredentialMeta:
    base: dict[str, object] = {
        "user_id": VECTORS["user_id"],
        "ib_id": VECTORS["ib_id"],
        "environment": VECTORS["environment"],
        "acnt_prdt_cd": VECTORS["acnt_prdt_cd"],
        "key_id": VECTORS["key_id"],
        "crypto_version": VECTORS["crypto_version"],
    }
    return CredentialMeta(**{**base, **over})  # type: ignore[arg-type]


def stored_of(field: str) -> bytes:
    v = next(v for v in VECTORS["vectors"] if v["field"] == field)
    return base64.b64decode(v["stored_value_base64"])


# --- T01 인터옵 벡터 ------------------------------------------------------


@pytest.mark.parametrize("v", VECTORS["vectors"], ids=lambda v: v["field"])
def test_벡터_복호화가_평문과_일치한다(v: dict) -> None:
    got = decrypt(base64.b64decode(v["stored_value_base64"]), meta(), v["field"])
    assert got == v["plaintext_utf8"]


@pytest.mark.parametrize("v", VECTORS["vectors"], ids=lambda v: v["field"])
def test_재암호화하면_바이트가_같다(v: dict) -> None:
    """고정 IV 라 결정적이다. Java 가 같은 확인을 하면 구현이 맞춰진다."""
    iv = bytes.fromhex(v["iv_hex"])
    aad = build_aad(meta(), v["field"])
    again = iv + AESGCM(KEY).encrypt(iv, v["plaintext_utf8"].encode(), aad)
    assert again == base64.b64decode(v["stored_value_base64"])


@pytest.mark.parametrize("v", VECTORS["vectors"], ids=lambda v: v["field"])
def test_AAD_문자열이_명세와_일치한다(v: dict) -> None:
    """💰 AAD 는 저장하지 않고 매번 재구성한다. 한 글자만 달라도 복호화가 실패한다."""
    assert build_aad(meta(), v["field"]).decode() == v["aad_utf8"]


@pytest.mark.parametrize("v", VECTORS["vectors"], ids=lambda v: v["field"])
def test_저장_길이는_평문_더하기_28(v: dict) -> None:
    stored = base64.b64decode(v["stored_value_base64"])
    assert len(stored) == len(v["plaintext_utf8"].encode()) + 28
    iv, _ = split(stored)
    assert iv.hex() == v["iv_hex"]


# --- T03 변조 -------------------------------------------------------------


@pytest.mark.parametrize("field", ALL_FIELDS)
@pytest.mark.parametrize(("where", "index"), [("IV", 0), ("CT", 13), ("Tag", -1)])
def test_1비트만_바꿔도_인증에_실패한다(field: str, where: str, index: int) -> None:
    data = bytearray(stored_of(field))
    data[index] ^= 0x01
    with pytest.raises(CryptoError) as e:
        decrypt(bytes(data), meta(), field)
    assert e.value.code == "CREDENTIAL_INTEGRITY_FAILED", where


# --- T04·T05 키·AAD ------------------------------------------------------


def test_다른_키로는_복호화되지_않는다(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(key_env_name("v1"), base64.b64encode(bytes(32)).decode())
    with pytest.raises(CryptoError) as e:
        decrypt(stored_of("app_key"), meta(), "app_key")
    assert e.value.code == "CREDENTIAL_INTEGRITY_FAILED"


def test_컬럼을_바꿔치기하면_실패한다() -> None:
    """💰 AAD 의 field 가 이걸 막는다. app_key 암호문을 secret_key 자리에 넣는 공격."""
    with pytest.raises(CryptoError) as e:
        decrypt(stored_of("app_key"), meta(), "secret_key")
    assert e.value.code == "CREDENTIAL_INTEGRITY_FAILED"


@pytest.mark.parametrize(
    "changed",
    [
        {"user_id": 2002},
        {"ib_id": 2},
        {"environment": "real"},
        {"acnt_prdt_cd": "02"},
    ],
    ids=["user_id", "ib_id", "environment", "acnt_prdt_cd"],
)
def test_메타데이터가_하나라도_다르면_실패한다(changed: dict) -> None:
    """다른 행으로 암호문을 옮겨 심는 것을 막는다.

    ⚠️ `account_id` 는 AAD 에 없다(2026-09-08 결정). 같은 user+ib+environment+
    acnt_prdt_cd 인 두 행 사이의 바꿔치기는 막지 못한다 — 의도된 절충이다.
    """
    with pytest.raises(CryptoError) as e:
        decrypt(stored_of("app_key"), meta(**changed), "app_key")
    assert e.value.code == "CREDENTIAL_INTEGRITY_FAILED"


def test_AAD_없이는_복호화되지_않는다() -> None:
    """💰 인증 실패 시 AAD 를 빼고 재시도하면 안 되는 이유."""
    from cryptography.exceptions import InvalidTag

    iv, ct = split(stored_of("app_key"))
    with pytest.raises(InvalidTag):
        AESGCM(KEY).decrypt(iv, ct, None)


# --- T06 키·버전 설정 ------------------------------------------------------


def test_모르는_key_id_는_즉시_실패한다() -> None:
    """🔒 다른 키를 차례로 시도하지 않는다. 오라클이 된다."""
    with pytest.raises(CryptoError) as e:
        decrypt(stored_of("app_key"), meta(key_id="v9"), "app_key")
    assert e.value.code == "KEY_NOT_FOUND"


@pytest.mark.parametrize("bad", ["V1", "v01", "v0", "", "v1 ", "1", "vv1"])
def test_잘못된_key_id_형식(bad: str) -> None:
    with pytest.raises(CryptoError) as e:
        decrypt(stored_of("app_key"), meta(key_id=bad), "app_key")
    assert e.value.code == "KEY_NOT_FOUND"


def test_지원하지_않는_crypto_version() -> None:
    with pytest.raises(CryptoError) as e:
        decrypt(stored_of("app_key"), meta(crypto_version=2), "app_key")
    assert e.value.code == "CRYPTO_VERSION_UNSUPPORTED"


def test_key_id_대문자_변환() -> None:
    assert key_env_name("v1") == "APPKEY_ENC_KEY_V1"
    assert key_env_name("v12") == "APPKEY_ENC_KEY_V12"


# --- T08 키 설정 검증 -----------------------------------------------------


@pytest.mark.parametrize("size", [16, 24, 31, 33])
def test_키_길이가_32바이트가_아니면_거부(size: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(key_env_name("v1"), base64.b64encode(bytes(size)).decode())
    with pytest.raises(CryptoError) as e:
        load_key("v1")
    assert e.value.code == "KEY_CONFIG_INVALID"


@pytest.mark.parametrize(
    "bad",
    [
        "not base64!!",
        "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
        "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=\n",
    ],
    ids=["invalid", "no-padding", "newline"],
)
def test_비표준_Base64_키를_거부한다(bad: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(key_env_name("v1"), bad)
    with pytest.raises(CryptoError) as e:
        load_key("v1")
    assert e.value.code == "KEY_CONFIG_INVALID"


def test_키가_아예_없으면_KEY_NOT_FOUND(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(key_env_name("v1"), raising=False)
    with pytest.raises(CryptoError) as e:
        load_key("v1")
    assert e.value.code == "KEY_NOT_FOUND"


# --- T07 형식 검증 --------------------------------------------------------


@pytest.mark.parametrize("size", [0, 12, 27])
def test_너무_짧은_암호문(size: int) -> None:
    with pytest.raises(CryptoError) as e:
        decrypt(bytes(size), meta(), "app_key")
    assert e.value.code == "CIPHERTEXT_FORMAT_INVALID"


def test_memoryview_도_받는다() -> None:
    """💰 psycopg 가 BYTEA 를 memoryview 로 줄 수 있다."""
    assert decrypt(memoryview(stored_of("cano_enc")), meta(), "cano_enc") == "01234567"


def test_BYTEA_에_base64_decode_를_또_적용하지_않는다() -> None:
    """이미 원시 바이트다. 한 번 더 디코딩하면 깨진다."""
    assert decrypt(stored_of("app_key"), meta(), "app_key") == "TEST_APP_KEY"


@pytest.mark.parametrize("field", ["appkey", "APP_KEY", "", "cano"])
def test_알_수_없는_필드명(field: str) -> None:
    with pytest.raises(CryptoError) as e:
        build_aad(meta(), field)
    assert e.value.code == "CIPHERTEXT_FORMAT_INVALID"


@pytest.mark.parametrize(
    "changed",
    [{"environment": "prod"}, {"environment": "vps"}, {"acnt_prdt_cd": "1"}, {"user_id": 0}],
    ids=["prod", "vps", "1자리", "0"],
)
def test_잘못된_메타데이터는_AAD_조립에서_막힌다(changed: dict) -> None:
    """구 표기 prod/vps 가 들어오면 InvalidTag 가 아니라 형식 오류로 잡힌다."""
    with pytest.raises(CryptoError) as e:
        build_aad(meta(**changed), "app_key")
    assert e.value.code == "CIPHERTEXT_FORMAT_INVALID"


# --- T09 UTF-8 ------------------------------------------------------------


@pytest.mark.parametrize(
    ("plain", "field"),
    [("한글평문테스트", "app_key"), ("00001234", "cano_enc")],
    ids=["한글", "선행0"],
)
def test_한글과_선행0이_보존된다(plain: str, field: str) -> None:
    """계좌번호의 선행 0 이 정수 변환으로 날아가면 안 된다."""
    iv = bytes(range(12))
    aad = build_aad(meta(), field)
    blob = iv + AESGCM(KEY).encrypt(iv, plain.encode(), aad)
    assert decrypt(blob, meta(), field) == plain


def test_잘못된_UTF8_은_대체문자로_숨기지_않는다() -> None:
    """💰 대체문자로 흘려보내면 깨진 앱키가 그대로 KIS 로 나간다."""
    iv = bytes(range(12))
    aad = build_aad(meta(), "app_key")
    blob = iv + AESGCM(KEY).encrypt(iv, b"\xff\xfe invalid", aad)
    with pytest.raises(CryptoError) as e:
        decrypt(blob, meta(), "app_key")
    assert e.value.code == "CREDENTIAL_PLAINTEXT_INVALID"


# --- 🔒 비밀값 노출 --------------------------------------------------------


def test_예외에_평문도_키도_담기지_않는다() -> None:
    """🔒 예외 메시지는 로그·트레이싱을 타고 나간다."""
    data = bytearray(stored_of("app_key"))
    data[13] ^= 0x01
    with pytest.raises(CryptoError) as e:
        decrypt(bytes(data), meta(), "app_key")

    text = f"{e.value}{e.value.args}"
    assert "TEST_APP_KEY" not in text
    assert VECTORS["key_base64"] not in text
    assert KEY.hex() not in text


def test_픽스처에_실제_운영키가_없다() -> None:
    """🔒 테스트 키는 0x00~0x1F 순차값이라 실수로 운영키를 넣으면 여기서 걸린다."""
    assert KEY == bytes(range(32))
    assert os.environ.get("APPKEY_ENC_KEY_V1") in (None, VECTORS["key_base64"])
