"""전송 계층과 무관한 요청·응답 계약.

HTTP 라우터와 (후속 작업인) MQ 컨슈머가 **같은 타입**을 쓰도록 여기 모아 둔다.
Java -> agent-server 실제 경로는 HTTP가 아니라 MQ이므로, 진입점이 늘어나도
orchestrator 시그니처는 바뀌지 않아야 한다.

출처: AI_MCP_Tool명세_v1.0 §1, §5.1
"""

from typing import Literal

from pydantic import AliasChoices, BaseModel, Field, model_validator

# MCP가 X-Env 헤더로 받는 값. `real`(실전) / `demo`(모의) — KIS 공식 표기.
#
# mcp-server/app/auth/context.py 의 VALID_ENVS 와 반드시 같아야 한다. 이 값은
# 인증정보 암복호화 AAD 에 그대로 들어가므로, 표기가 어긋나면 전 tool 이
# MISSING_CONTEXT 로 떨어지거나 복호화가 InvalidTag 로만 실패한다.
# (2026-09-08 mcp-server 가 prod/vps → real/demo 로 바꿨다. 별칭은 두지 않는다.)
Env = Literal["real", "demo"]


class AgentRequest(BaseModel):
    """에이전트 1회 실행에 필요한 입력.

    user_id / env / trace_id 는 Java가 MQ payload에 실어 보내며,
    MCP 호출 시 X-User-Id / X-Env / X-Trace-Id 헤더로 옮겨진다.
    """

    message: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    env: Env
    trace_id: str = Field(min_length=1)
    # 생략하면 새 대화로 시작한다.
    thread_id: str | None = None


class OrderApproval(BaseModel):
    """create_order_draft 가 만든 승인안.

    프론트가 승인 UI를 그려야 하므로 응답 텍스트에 묻지 않고 별도 필드로 올린다.
    expires_at 은 발급 +3분이며, 만료되면 재발급이 필요하다.
    """

    approval_id: str = Field(validation_alias=AliasChoices("approval_id", "approvalId"))
    env: Env
    symbol: str
    name: str
    side: Literal["BUY", "SELL"]
    qty: int
    order_type: Literal["LIMIT", "MARKET"] = Field(
        validation_alias=AliasChoices("order_type", "orderType")
    )
    price: int | None = None
    estimated_amount: int = Field(
        validation_alias=AliasChoices("estimated_amount", "estimatedAmount")
    )
    is_estimate: bool = Field(
        default=False,
        validation_alias=AliasChoices("is_estimate", "isEstimate"),
    )
    reference_price: int | None = Field(
        default=None,
        validation_alias=AliasChoices("reference_price", "referencePrice"),
    )
    worst_case_amount: int | None = Field(
        default=None,
        validation_alias=AliasChoices("worst_case_amount", "worstCaseAmount"),
    )
    is_full_sell: bool = Field(
        default=False,
        validation_alias=AliasChoices("is_full_sell", "isFullSell"),
    )
    profit_loss: int | None = Field(
        default=None,
        validation_alias=AliasChoices("profit_loss", "profitLoss"),
    )
    profit_loss_rate: float | None = Field(
        default=None,
        validation_alias=AliasChoices("profit_loss_rate", "profitLossRate"),
    )
    expires_at: str = Field(validation_alias=AliasChoices("expires_at", "expiresAt"))
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_order_price(self) -> OrderApproval:
        if self.order_type == "LIMIT" and self.price is None:
            raise ValueError("지정가 승인안에는 price가 필요합니다.")
        if self.order_type == "MARKET" and self.price is not None:
            raise ValueError("시장가 승인안의 price는 null이어야 합니다.")
        return self


class AgentResult(BaseModel):
    """에이전트 1회 실행 결과."""

    reply: str
    thread_id: str
    # 이번 턴에서 주문 승인안이 만들어졌을 때만 채워진다.
    approval: OrderApproval | None = None
