"""MQ 세션 계약 검증기 (v0.1.0, PROPOSED).

두 가지를 본다.

1. **스키마 ↔ 예시**  `examples/` 는 전부 통과해야 하고 `examples/invalid/` 는
   전부 실패해야 한다. "실패해야 하는 예시"를 함께 돌리지 않으면 스키마가
   느슨해진 것을 눈치채지 못한다.
2. **계약 ↔ 코드 드리프트**  `app/schemas.py` 와 `app/auth/context.py` 를 AST 로
   읽어 필드/Env 표기를 대조한다. import 하지 않으므로 의존성이 필요 없다.

실행:

    python AI/contracts/validate_contracts.py
    uv run --with jsonschema AI/contracts/validate_contracts.py

`jsonschema` 가 없으면 1번은 건너뛰고 2번만 돌린 뒤 실패로 끝낸다.
브로커나 실제 KIS 에 붙지 않는다. 순수 파일 검증이다.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from typing import Any

CONTRACTS = Path(__file__).resolve().parent
SCHEMAS = CONTRACTS / "schemas"
EXAMPLES = CONTRACTS / "examples"
AI_ROOT = CONTRACTS.parent

AGENT_SCHEMAS_PY = AI_ROOT / "agent-server" / "app" / "schemas.py"
MCP_CONTEXT_PY = AI_ROOT / "mcp-server" / "app" / "auth" / "context.py"

REQUEST_SCHEMA = "agent-request.v0.1.schema.json"
RESPONSE_SCHEMA = "agent-response.v0.1.schema.json"
APPROVAL_SCHEMA = "order-approval.v0.1.schema.json"
SESSION_SCHEMA = "session-binding.v0.1.schema.json"

failures: list[str] = []
notes: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print(f"  FAIL {msg}")


def note(msg: str) -> None:
    notes.append(msg)
    print(f"  NOTE {msg}")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def strip_meta(doc: Any) -> Any:
    """예시 파일의 `_why` 같은 주석 키를 뺀다. 검증 대상은 순수 payload 다."""
    if isinstance(doc, dict):
        return {k: v for k, v in doc.items() if not k.startswith("_")}
    return doc


def schema_for(path: Path) -> str:
    name = path.name
    if name.startswith("request."):
        return REQUEST_SCHEMA
    if name.startswith("response."):
        return RESPONSE_SCHEMA
    raise SystemExit(f"예시 파일 이름은 request./response. 로 시작해야 한다: {path}")


# --- 1. 스키마 <-> 예시 -------------------------------------------------------


def build_validators() -> dict[str, Any] | None:
    try:
        from jsonschema import Draft202012Validator
        from referencing import Registry, Resource
    except ImportError:
        return None

    registry = Registry()
    for schema_path in sorted(SCHEMAS.glob("*.json")):
        resource = Resource.from_contents(load_json(schema_path))
        registry = registry.with_resource(schema_path.name, resource)

    validators: dict[str, Any] = {}
    for name in (REQUEST_SCHEMA, RESPONSE_SCHEMA):
        schema = load_json(SCHEMAS / name)
        Draft202012Validator.check_schema(schema)
        validators[name] = Draft202012Validator(schema, registry=registry)
    return validators


def check_examples(validators: dict[str, Any]) -> None:
    print("[1] 스키마 <-> 예시")

    valid_files = sorted(EXAMPLES.glob("*.json"))
    invalid_files = sorted((EXAMPLES / "invalid").glob("*.json"))
    if not valid_files or not invalid_files:
        fail("예시 파일을 찾지 못했다.")
        return

    for path in valid_files:
        doc = strip_meta(load_json(path))
        errors = sorted(validators[schema_for(path)].iter_errors(doc), key=lambda e: e.json_path)
        if errors:
            fail(f"{path.name} 은 통과해야 하는데 실패: {errors[0].json_path} - {errors[0].message}")
        else:
            print(f"  ok   {path.name}")

    for path in invalid_files:
        doc = strip_meta(load_json(path))
        errors = list(validators[schema_for(path)].iter_errors(doc))
        if errors:
            print(f"  ok   invalid/{path.name} (거절됨)")
        else:
            fail(f"invalid/{path.name} 은 거절돼야 하는데 통과했다. 스키마가 느슨하다.")


# --- 2. 계약 <-> 코드 드리프트 -------------------------------------------------


def _class_fields(tree: ast.Module, class_name: str) -> list[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return [
                stmt.target.id
                for stmt in node.body
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
            ]
    raise SystemExit(f"{class_name} 을 찾지 못했다. 코드가 옮겨졌는지 확인할 것.")


def _literal_values(tree: ast.Module, name: str) -> list[str]:
    """`Env = Literal["a", "b"]` 형태에서 값을 꺼낸다."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if name not in targets or not isinstance(node.value, ast.Subscript):
            continue
        slice_node = node.value.slice
        elts = slice_node.elts if isinstance(slice_node, ast.Tuple) else [slice_node]
        return [e.value for e in elts if isinstance(e, ast.Constant)]
    raise SystemExit(f"{name} Literal 을 찾지 못했다.")


def _camel(snake: str) -> str:
    head, *rest = snake.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def check_drift() -> None:
    print("[2] 계약 <-> 코드 드리프트")

    agent_tree = ast.parse(AGENT_SCHEMAS_PY.read_text(encoding="utf-8"))
    mcp_tree = ast.parse(MCP_CONTEXT_PY.read_text(encoding="utf-8"))

    request_schema = load_json(SCHEMAS / REQUEST_SCHEMA)
    approval_schema = load_json(SCHEMAS / APPROVAL_SCHEMA)
    session_schema = load_json(SCHEMAS / SESSION_SCHEMA)

    # AgentRequest 의 모든 입력이 봉투 어딘가에서 온다는 것.
    envelope_sources = {
        "message": "payload.message",
        "user_id": "session.userId",
        "env": "session.env",
        "trace_id": "traceId",
        "thread_id": "session.threadId",
    }
    agent_request_fields = _class_fields(agent_tree, "AgentRequest")
    missing = [f for f in agent_request_fields if f not in envelope_sources]
    if missing:
        fail(f"AgentRequest 에 봉투 매핑이 없는 필드: {', '.join(missing)}")
    else:
        print(f"  ok   AgentRequest {len(agent_request_fields)}개 필드가 모두 봉투에 매핑된다")

    if set(request_schema["properties"]["payload"]["properties"]) != {"message"}:
        fail("payload 는 message 하나만 담아야 한다. 신뢰 컨텍스트는 session 으로 간다.")
    else:
        print("  ok   payload 는 message 만 담는다 (LLM 입력과 신뢰 컨텍스트 분리)")

    # AgentResult 가 응답 result 로 온전히 옮겨지는지.
    result_props = set(load_json(SCHEMAS / RESPONSE_SCHEMA)["properties"]["result"]["properties"])
    agent_result_fields = {_camel(f) for f in _class_fields(agent_tree, "AgentResult")}
    # threadId 는 봉투의 session 으로 올라간다.
    unmapped = agent_result_fields - result_props - {"threadId"}
    if unmapped:
        fail(f"응답 result 에 자리가 없는 AgentResult 필드: {', '.join(sorted(unmapped))}")
    else:
        print("  ok   AgentResult 가 result/session 으로 전부 옮겨진다")

    # OrderApproval <-> 승인안 스키마.
    approval_fields = _class_fields(agent_tree, "OrderApproval")
    schema_props = set(approval_schema["properties"])
    missing_in_schema = [f for f in approval_fields if _camel(f) not in schema_props]
    if missing_in_schema:
        fail(f"승인안 스키마에 없는 OrderApproval 필드: {', '.join(missing_in_schema)}")
    else:
        print(f"  ok   OrderApproval {len(approval_fields)}개 필드가 승인안 스키마에 있다")

    extra_in_schema = sorted(schema_props - {_camel(f) for f in approval_fields})
    if extra_in_schema:
        note(f"스키마에만 있는 승인안 필드(코드가 무시함): {', '.join(extra_in_schema)}")

    # Env 표기. 계약은 MCP 를 따른다.
    mcp_envs = _literal_values(mcp_tree, "Env")
    agent_envs = _literal_values(agent_tree, "Env")
    schema_envs = session_schema["properties"]["env"]["enum"]

    if sorted(schema_envs) != sorted(mcp_envs):
        fail(f"계약 env {schema_envs} 가 MCP env {mcp_envs} 와 다르다.")
    else:
        print(f"  ok   계약 env == MCP env {mcp_envs}")

    if sorted(agent_envs) != sorted(mcp_envs):
        note(
            f"agent-server Env {agent_envs} 가 MCP {mcp_envs} 와 아직 다르다 "
            "— Task 130 정렬 대기. 정렬 전에는 MQ 소비자가 env 를 그대로 넘길 수 없다."
        )
    else:
        print(f"  ok   agent-server env == MCP env {mcp_envs}")


def main() -> int:
    validators = build_validators()
    if validators is None:
        print("[1] 건너뜀 - jsonschema/referencing 이 없다.")
        print("    uv run --with jsonschema AI/contracts/validate_contracts.py")
        failures.append("jsonschema 미설치로 스키마 검증을 못 했다.")
    else:
        check_examples(validators)
    print()
    check_drift()

    print()
    if notes:
        print(f"NOTE {len(notes)}건 (실패 아님)")
    if failures:
        print(f"FAILED {len(failures)}건")
        return 1
    print("PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
