"""인터옵 테스트 벡터 생성기.

    uv run python scripts/crypto_vectors.py          # 현재 픽스처와 일치하는지 확인
    uv run python scripts/crypto_vectors.py --write  # 픽스처 다시 생성

Java 담당이 아직 없어서 방향을 뒤집었다. **Python 이 벡터를 만들고 Java 가 맞춘다.**
Java 는 이 벡터로 두 가지를 확인하면 구현이 맞춰진 것이다.

    ① 같은 벡터를 복호화해 평문이 일치하는가
    ② 같은 평문·키·IV 로 암호화해 **바이트가 일치**하는가

🔒 여기 쓰이는 키·평문은 전부 공개 테스트 값이다. 실제 KIS 발급값도 운영 키도 아니다.
   키가 0x00~0x1F 순차값이라 실수로 운영 키를 넣으면 눈에 띈다.

⚠️ **고정 IV 는 테스트 전용이다.** 운영 암호화는 매번 새 난수 IV 를 써야 한다.
   같은 키로 IV 를 재사용하면 평문의 XOR 이 드러나고 인증 키까지 노출된다.
   그래서 이 파일은 `app/` 이 아니라 `scripts/` 에 있고, 운영 코드가 import 하지 않는다.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402

from app.auth.crypto import CredentialMeta, build_aad  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "crypto" / (
    "interop_vectors.json"
)

# 🔒 공개 테스트 키. 0x00~0x1F 순차 바이트.
KEY = bytes(range(32))
META = CredentialMeta(
    user_id=2001,
    ib_id=1,
    environment="demo",
    acnt_prdt_cd="01",
    key_id="v1",
    crypto_version=1,
)

# (field, 평문, 고정 IV). 평문은 형식만 흉내 낸 더미다.
CASES = [
    ("app_key", "TEST_APP_KEY", bytes(range(0, 12))),
    ("secret_key", "TEST_SECRET_KEY", bytes(range(12, 24))),
    ("cano_enc", "01234567", bytes(range(24, 36))),
]

NOTE = (
    "🔒 공개 테스트 전용 값이다. 실제 KIS 발급값도, 운영 키도 아니다. "
    "key_base64 는 0x00~0x1F 순차 바이트라 한눈에 테스트용인 게 보인다. "
    "운영 키 맵과 절대 공유하지 않는다. "
    "⚠️ 고정 IV 는 테스트 전용이며 운영 암호화는 매번 새 난수 IV 를 쓴다."
)


def build() -> dict:
    vectors = []
    for field, plain, iv in CASES:
        aad = build_aad(META, field)
        stored = iv + AESGCM(KEY).encrypt(iv, plain.encode("utf-8"), aad)
        vectors.append(
            {
                "field": field,
                "plaintext_utf8": plain,
                "iv_hex": iv.hex(),
                "aad_utf8": aad.decode("utf-8"),
                "stored_value_base64": base64.b64encode(stored).decode(),
            }
        )
    return {
        "_note": NOTE,
        "_spec": "kis-credential-encryption-spec-v1.md §12.1",
        "_generator": "scripts/crypto_vectors.py",
        "crypto_version": META.crypto_version,
        "key_id": META.key_id,
        "key_base64": base64.b64encode(KEY).decode(),
        "user_id": META.user_id,
        "ib_id": META.ib_id,
        "environment": META.environment,
        "acnt_prdt_cd": META.acnt_prdt_cd,
        "vectors": vectors,
    }


def main() -> int:
    fresh = build()
    if "--write" in sys.argv:
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(json.dumps(fresh, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"생성 완료 → {FIXTURE.relative_to(Path.cwd())}")
        return 0

    if not FIXTURE.exists():
        print("픽스처가 없다. --write 로 생성할 것.", file=sys.stderr)
        return 1

    current = json.loads(FIXTURE.read_text(encoding="utf-8"))
    same = all(
        a["stored_value_base64"] == b["stored_value_base64"] and a["aad_utf8"] == b["aad_utf8"]
        for a, b in zip(fresh["vectors"], current.get("vectors", []), strict=False)
    ) and len(fresh["vectors"]) == len(current.get("vectors", []))

    for v in fresh["vectors"]:
        print(f"  {v['field']:12} aad={v['aad_utf8']}")
    print("\n픽스처와 일치" if same else "\n⚠️ 픽스처와 다르다. --write 로 갱신할 것.")
    return 0 if same else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.exit(main())
