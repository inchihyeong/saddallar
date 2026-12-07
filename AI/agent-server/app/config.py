"""애플리케이션 설정.

환경변수(.env)를 읽어 들인다. 키가 없어도 import 자체는 실패하지 않아야 한다.
테스트가 실제 LLM 호출 없이 그래프를 컴파일할 수 있어야 하기 때문이다.
실제 호출 시점의 검증은 `require_gms_credentials()`가 담당한다.
"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # GMS (OpenAI 호환 게이트웨이) — 값이 없으면 빈 문자열로 두고 호출 시점에 검증한다.
    gms_base_url: str = ""
    gms_api_key: str = ""

    # MCP Streamable HTTP endpoint. 로컬에서는 MCP 서버를 8000번 포트에 띄운다.
    mcp_server_url: str = "http://127.0.0.1:8000/mcp"

    # 노드별 모델. 크레딧 제약으로 mini/nano에서 시작하며, 승급은 이 값만 바꾸면 된다.
    llm_model_agent: str = "5.4-mini"
    llm_model_utility: str = "5.4-nano"

    llm_temperature: float = 0.0

    # 루프 폭주로 크레딧이 소진되는 것을 막는 상한.
    max_iterations: int = 5
    # router + (agent -> tool -> 선택적 후처리) 반복 + 최종 응답 + 최종 가드레일을 수용한다.
    recursion_limit: int = 18

    # 타임아웃 예산: Java 20s > agent 15s > MCP 8s > KIS 2.5s
    # (AI_MCP_Tool명세_v1.0 §8 미결 3 - 09-03 확정)
    agent_timeout_seconds: float = 15.0
    mcp_timeout_seconds: float = 8.0
    # 최종 가드레일 판정은 agent 예산 안에서 돈다. 넘기면 판정 없이 답변을 내보낸다.
    final_guardrail_timeout_seconds: float = 4.0

    # --- Kafka 워커 (python_ai_worker_spec_v0.1) ---
    # Java 가 ai.chat.request 에 요청을 넣고, 우리는 ai.chat.events 로 진행·결과를 보낸다.
    # 토픽·그룹 이름은 BE `AiKafkaTopics`·`AiKafkaConsumerConfig` 와 글자 단위로 같아야 한다.
    kafka_bootstrap_servers: str = "127.0.0.1:9092"
    kafka_request_topic: str = "ai.chat.request"
    kafka_events_topic: str = "ai.chat.events"
    kafka_consumer_group: str = "ai-chat-workers"
    # 한 워커가 동시에 처리할 요청 수. LLM 동시 호출 한도와 같아야 한다 — 기본값(무제한)이면
    # 백로그를 한 번에 집어삼켜 GMS 크레딧이 폭발한다.
    kafka_max_poll_records: int = 1
    # 워커 프로세스의 k8s probe 용 HTTP 포트. 컨슈머와 같은 프로세스에서 뜬다.
    worker_health_port: int = 8002

    # 💰 워커가 MCP 에 보내는 X-Env. 2026-09-20 결정 — Java 요청에 env 가 없어 real 로 고정한다.
    # 모의투자(demo) 사용자를 받으려면 Java 가 payload 에 env 를 실어야 하고 그때 이 값을 뺀다.
    worker_env: Literal["real", "demo"] = "real"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def require_gms_credentials(settings: Settings) -> None:
    """GMS 호출 직전에 필수 값이 채워졌는지 확인한다."""
    required = (
        ("GMS_BASE_URL", settings.gms_base_url),
        ("GMS_API_KEY", settings.gms_api_key),
    )
    missing = [name for name, value in required if not value]
    if missing:
        raise RuntimeError(
            f".env에 {', '.join(missing)} 값이 필요합니다. .env.example을 참고하세요."
        )
