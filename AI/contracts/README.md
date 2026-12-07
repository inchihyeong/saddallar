# AI/contracts

전송 계층 계약 문서와 기계 판독 스키마를 둔다. **런타임 코드는 여기 없다.**
`agent-server` / `mcp-server` 는 이 디렉터리를 import 하지 않는다 — 계약이
코드를 따라가는지 확인하는 것은 `validate_contracts.py` 의 몫이다.

## 파일

| 파일 | 내용 |
| --- | --- |
| `mq-session-contract.v0.1.md` | **BE ↔ agent-server MQ 요청/응답 · 세션 계약 (PROPOSED).** 본문. |
| `schemas/agent-request.v0.1.schema.json` | 요청 봉투 |
| `schemas/agent-response.v0.1.schema.json` | 응답 봉투 |
| `schemas/session-binding.v0.1.schema.json` | 세션 결속 (`userId`/`chatId`/`threadId`/`env`) |
| `schemas/order-approval.v0.1.schema.json` | MCP `create_order_draft` 통과값 |
| `examples/*.json` | 통과해야 하는 예시 |
| `examples/invalid/*.json` | **거절돼야 하는** 예시. `_why` 키에 이유를 적는다(검증 전에 제거된다). |
| `validate_contracts.py` | 예시 검증 + 코드 드리프트 검사 |

## 검증

```
python AI/contracts/validate_contracts.py
uv run --with jsonschema AI/contracts/validate_contracts.py   # jsonschema 가 없을 때
```

브로커·KIS·MCP 어디에도 붙지 않는다. 파일만 읽는다.

## 상태

`v0.1.0` 은 **PROPOSED** 다. 사용자 승인 전이며, 브로커·토폴로지·저장소·팀 간
경계는 문서 §14 에 OPEN 으로 남아 있다. 확정된 것으로 인용하지 않는다.
