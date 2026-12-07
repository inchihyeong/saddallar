"""HTTP 엔드포인트.

⚠️ /chat 은 **로컬 개발·디버깅 전용**이다.
프로덕션에서 Java -> agent-server 는 HTTP가 아니라 MQ이므로, 실제 진입점은
후속 작업인 MQ 컨슈머다. 둘 다 orchestrator.run(AgentRequest) 을 호출한다.
(AI_MCP_Tool명세_v1.0 §1 - "Java→agent-server는 HTTP가 아니라 MQ라 헤더가 없다")
"""

from typing import Annotated

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from app.schemas import AgentRequest, AgentResult, Env
from app.services import orchestrator

router = APIRouter()


class ChatBody(BaseModel):
    message: str = Field(min_length=1)
    # 생략하면 새 대화로 시작한다.
    thread_id: str | None = None


@router.get("/health")
async def health() -> dict[str, str]:
    """의존성 없는 헬스체크."""
    return {"status": "ok"}


@router.post("/chat", response_model=AgentResult)
async def chat(
    body: ChatBody,
    x_user_id: Annotated[str, Header()] = "dev-user",
    x_env: Annotated[Env, Header()] = "demo",
    x_trace_id: Annotated[str, Header()] = "dev-trace",
) -> AgentResult:
    """개발용 대화 엔드포인트.

    MQ payload에 실려 올 컨텍스트를 헤더로 흉내 낸다. 기본값은 로컬 편의용이며
    프로덕션 경로에서는 Java가 값을 반드시 채운다. x-env 기본값은 모의투자(demo)로,
    로컬에서 실수로 실전 계좌를 건드리지 않도록 안전한 쪽을 둔다.
    """
    request = AgentRequest(
        message=body.message,
        user_id=x_user_id,
        env=x_env,
        trace_id=x_trace_id,
        thread_id=body.thread_id,
    )

    return await orchestrator.run(request)
