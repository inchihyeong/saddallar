"""실행 환경(X-Env) 계약이 mcp-server 와 어긋나지 않는지 지킨다.

이 값은 인증정보 암복호화 AAD 에 그대로 들어가므로, agent-server 와
mcp-server 의 표기가 한 글자라도 다르면 전 tool 이 MISSING_CONTEXT 로
떨어지거나 복호화가 InvalidTag 로만 실패한다. 라이브 네트워크 없이
소스만 비교해 회귀를 막는다.
"""

import ast
import typing
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas import Env, OrderApproval

# KIS 공식 표기. mcp-server/app/auth/context.py 가 원본이다.
EXPECTED_ENVS = {"real", "demo"}

_MCP_CONTEXT = (
    Path(__file__).resolve().parents[3] / "mcp-server" / "app" / "auth" / "context.py"
)


def _approval_payload(env: str) -> dict:
    return {
        "approvalId": "approval-1",
        "env": env,
        "symbol": "005930",
        "name": "삼성전자",
        "side": "BUY",
        "qty": 1,
        "orderType": "MARKET",
        "price": None,
        "estimatedAmount": 1000,
        "expiresAt": "2026-09-07T12:03:00+09:00",
    }


def test_env_literal_is_exactly_real_and_demo():
    assert set(typing.get_args(Env)) == EXPECTED_ENVS


@pytest.mark.parametrize("env", sorted(EXPECTED_ENVS))
def test_order_approval_accepts_kis_notation(env):
    assert OrderApproval.model_validate(_approval_payload(env)).env == env


@pytest.mark.parametrize("legacy", ["prod", "vps"])
def test_order_approval_rejects_legacy_notation(legacy):
    with pytest.raises(ValidationError):
        OrderApproval.model_validate(_approval_payload(legacy))


def _literal_values(source: str, name: str) -> set[str]:
    """`<name> = Literal["a", "b"]` 에서 값 집합을 뽑는다."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        targets = {t.id for t in node.targets if isinstance(t, ast.Name)}
        if name not in targets:
            continue
        sub = node.value
        if isinstance(sub, ast.Subscript):
            elts = sub.slice.elts if isinstance(sub.slice, ast.Tuple) else [sub.slice]
            return {e.value for e in elts if isinstance(e, ast.Constant)}
    raise AssertionError(f"{name} 정의를 찾지 못했습니다: {name}")


@pytest.mark.skipif(
    not _MCP_CONTEXT.exists(),
    reason="mcp-server 소스가 워크스페이스에 없음 (단독 체크아웃)",
)
def test_agent_env_matches_mcp_server_contract():
    source = _MCP_CONTEXT.read_text(encoding="utf-8")
    mcp_env = _literal_values(source, "Env")

    assert mcp_env == set(typing.get_args(Env)), (
        "agent-server schemas.Env 와 mcp-server auth.context.Env 표기가 다릅니다. "
        "X-Env 는 암복호화 AAD 에 쓰이므로 반드시 같아야 합니다."
    )
    assert mcp_env == EXPECTED_ENVS
