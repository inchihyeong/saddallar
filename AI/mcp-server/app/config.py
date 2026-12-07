"""환경 설정.

값은 전부 환경변수 또는 `.env` 에서 온다. 키를 소스에 적지 않는다.
"""

import os
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(".env")

# 🔒 `.env` 에서 `os.environ` 으로 옮길 이름의 접두어. **이것만** 옮긴다.
#
# 💰 `app/auth/crypto.py` 의 `load_key()` 는 `os.environ` 에서 직접 읽는다 —
# 이름이 `APPKEY_ENC_KEY_` + key_id 로 **동적이라** pydantic-settings 가 필드로
# 잡을 수 없기 때문이다. 그런데 pydantic-settings 는 `.env` 를 자기 필드로만
# 읽고 `os.environ` 에 넣지 않는다. 그래서 `.env.example` 이 안내하는 대로 키를
# `.env` 에 적어도 `load_key()` 가 못 찾고 `KEY_NOT_FOUND` 가 난다.
#
# 운영(k8s Secret)은 진짜 환경변수라 이 경로를 타지 않는다. **로컬 전용 보정이다.**
_KEY_PREFIX = "APPKEY_ENC_KEY_"


def _load_keys_from_env_file(path: Path = ENV_FILE) -> None:
    """🔒 `.env` 의 암호화 키를 `os.environ` 으로 옮긴다.

    **접두어가 맞는 줄만 옮긴다.** `.env` 를 통째로 넣으면 `KIS_APPKEY` 같은 값이
    환경변수가 되어 이 프로세스가 띄우는 **모든 자식 프로세스에 상속된다.**
    노출 면적을 넓힐 이유가 없다.

    **이미 있는 환경변수는 덮지 않는다.** 운영에서 Secret 으로 주입한 값이
    레포에 남은 `.env` 에 밀리면 안 된다.
    """
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:  # pragma: no cover - 권한·깨진 파일
        return

    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        if not name.startswith(_KEY_PREFIX) or name in os.environ:
            continue
        # 따옴표로 감싼 값도 받는다. 🔒 값을 로그에 찍지 않는다.
        value = value.strip().strip("'\"")
        if value:
            os.environ[name] = value


_load_keys_from_env_file()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- 서버 ---
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # --- 동작 모드 ---
    # mock: KIS를 호출하지 않고 픽스처로 응답한다. 검증 로직은 그대로 동작.
    mcp_mode: Literal["mock", "live"] = "mock"
    # 종목마스터를 KIS CDN 에서 다시 받는 주기(일). live 기동 직후 한 번 + 이 주기마다.
    # 0 이면 안 받고 커밋된 스냅샷만 쓴다. 신규 상장은 주 단위로 반영되면 충분하다.
    stock_master_refresh_days: int = 7

    # --- KIS ---
    kis_base_url: str = "https://openapi.koreainvestment.com:9443"
    kis_timeout: float = 2.5
    kis_appkey: str = ""
    kis_appsecret: str = ""
    # 계좌번호. KIS Open API는 계좌 목록 조회를 제공하지 않으므로 외부에서 받아야 한다.
    # 개발 중엔 .env, 운영에선 사용자가 온보딩에서 입력한 값을 Java DB에서 읽는다.
    kis_cano: str = ""  # 앞 8자리
    kis_acnt_prdt_cd: str = "01"  # 뒤 2자리

    # --- 인증정보 암복호화 ---
    # 🔒 AES 키는 **환경변수로만** 온다. 키 자체는 여기에도 .env.example 에도 없다.
    #
    # 이름 규칙: "APPKEY_ENC_KEY_" + key_id 대문자   (key_id "v1" → APPKEY_ENC_KEY_V1)
    # 값 형식:   32바이트를 Base64 표준 인코딩(패딩 유지)한 문자열
    #
    # pydantic-settings 는 동적 이름을 필드로 못 잡으므로 os.environ 에서 직접 읽는다.
    # → app/auth/crypto.py 의 load_key()
    #
    # 아래는 **암호화를 하는 쪽(Java)** 이 쓰는 값이다. MCP 는 복호화만 하므로
    # 참조하지 않지만, 같은 .env 를 공유하는 로컬 개발 편의를 위해 자리를 둔다.
    appkey_enc_current_key_id: str = "v1"

    # --- Redis ---
    # 🔒 MCP 는 Redis 를 **읽기만 한다** (2026-09-07 확정).
    # 토큰과 trading:enabled 를 읽을 뿐이고 쓰는 키는 하나도 없다.
    # 읽기 전용 커넥션으로 열어 쓰기를 구조적으로 차단할 것.
    # 💰 host 를 localhost 가 아니라 127.0.0.1 로 쓴다.
    #
    # 도커가 포트를 127.0.0.1(IPv4)에만 바인딩하는데 Windows 의 localhost 는
    # ::1(IPv6) 을 먼저 시도한다. 실패 후 IPv4 로 넘어가느라 첫 연결에 2초가
    # 걸렸고, 짧은 타임아웃이 그 전에 잘려 "Redis 가 죽었다"로 보였다.
    redis_url: str = "redis://:test1234@127.0.0.1:6379/0"
    redis_timeout: float = 3.0

    # --- DB ---
    # 🔒 MCP 는 accounts 를 **읽기만 한다**. 쓰는 테이블이 없다.
    # 커넥션에 read_only 를 걸어 쓰기를 구조적으로 차단한다.
    #
    # 스키마는 레포의 Flyway 마이그레이션이 단일 소스다 (database/README).
    # 애플리케이션은 DDL 을 실행하지 않는다.
    database_url: str = "postgresql://testuser:test1234@127.0.0.1:5432/four_dollars_test"

    # 커넥션은 user_id 인덱스 조회 한 번에만 쓰이고 1ms 안에 반납된다. 오래
    # 잡고 있는 쿼리가 없어 동시성이 곧 커넥션 수가 되지 않는다. 실제 상한은
    # LangGraph 가 tool 을 병렬 호출하는 개수(3~5)다. 10 이면 넉넉하고,
    # Postgres max_connections(기본 100)를 Java 와 나눠 써도 남는다.
    db_pool_min: int = 1
    db_pool_max: int = 10
    db_timeout: float = 2.5

    # --- 거래 안전장치 (AI_MCP_안전장치_런북.md) ---
    # 기본값은 전부 "막는" 쪽이다. 켜는 건 명시적으로.
    trading_enabled: bool = False
    dev_mode: bool = True
    dev_symbol_whitelist: str = "005930"
    dev_max_qty: int = 1
    dev_max_amount: int = 10_000
    dev_daily_order_limit: int = 20
    # 시장가 허용 (2026-09-03 결정). false 면 지정가만.
    # 시장가는 체결가가 확정되지 않으므로 금액·잔고 검증을 상한가 기준으로 한다.
    allow_market_order: bool = True

    # --- 장 운영시간 ---
    # Mock 모드에서 MARKET_CLOSED 를 강제할지. 기본은 끈다.
    #
    # 개발 시간 대부분이 장 마감 후라, 켜면 시세·주문 tool 이 전부 막혀
    # Mock 의 존재 이유가 사라진다. 이 경로를 테스트할 때만 켠다.
    # 실연동(MCP_MODE=live)에서는 이 값과 무관하게 항상 판정한다.
    mock_market_closed: bool = False

    @property
    def whitelist(self) -> frozenset[str]:
        return frozenset(s.strip() for s in self.dev_symbol_whitelist.split(",") if s.strip())


settings = Settings()
