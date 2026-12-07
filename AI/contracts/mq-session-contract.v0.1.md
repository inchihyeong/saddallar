# BE ↔ agent-server MQ 요청/응답 · 세션 계약 v0.1.0

> **상태: PROPOSED (초안).** 사용자 승인 전이다. 브로커·토폴로지·저장소·팀 간
> 경계는 아직 결정되지 않았고, 이 문서에서 `PROPOSED` / `OPEN` 으로 표시한 것은
> 하나도 확정이 아니다. 확정된 것으로 옮겨 적지 않는다.
>
> 대상 Task: S15P21D103-131 (이 문서), 후속 구현 Task 127 · 128.
> 127/128 의 공식 제목은 이 문서에서 확인하지 않았고, 코디네이터가 지정한
> 번호만 §13 에서 참조한다.

---

## 0. 무엇이 근거이고 무엇이 제안인가

이 문서의 **사실**은 전부 `5d579c7` 시점의 코드에서 읽은 것이고, 각 절에 파일
경로를 적어 두었다. 코드에 없는 것은 전부 제안이다.

| 표시 | 뜻 |
| --- | --- |
| (근거) | 지금 코드에 있는 동작. 바꾸려면 별도 승인이 필요하다. |
| PROPOSED | 이 문서가 제안하는 값·규칙. 승인 전. |
| OPEN | 결정 자체가 아직 없다. 담당·근거가 더 필요하다. |

**주장하지 않는 것 두 가지.**

1. **exactly-once 를 주장하지 않는다.** §8 에 남아 있는 실패 창 때문에
   at-least-once 이고, 중복 제거는 저장소가 정해진 뒤에야 성립한다.
2. **traceId 의 유일성을 주장하지 않는다.** 코드 어디에도 유일성을 만드는
   지점이 없다 — MCP 는 헤더로 받아 그대로 쓸 뿐이다
   (`AI/mcp-server/app/auth/context.py`). 그래서 traceId 는 상관 키도,
   중복 제거 키도 아니다.

---

## 1. 현재 베이스라인 (근거)

| 사실 | 근거 파일 |
| --- | --- |
| Java → agent-server 는 HTTP 가 아니라 MQ 다. `/chat` 은 로컬 개발 전용. | `agent-server/app/api/routes.py` |
| 전송 계층과 무관하게 진입점은 `orchestrator.run(AgentRequest) -> AgentResult` 하나다. | `agent-server/app/services/orchestrator.py` |
| `AgentRequest = {message, user_id, env, trace_id, thread_id?}` | `agent-server/app/schemas.py` |
| `AgentResult = {reply, thread_id, approval?}` | 같은 파일 |
| `thread_id` 가 없으면 `uuid4()` 로 새로 만든다. | `orchestrator.run()` |
| 체크포인터는 프로세스 전역 `InMemorySaver` 1개다. **비영속·프로세스 로컬.** | `orchestrator.py` |
| 신뢰 컨텍스트(`user_id`/`env`/`trace_id`)는 `RequestContext`(frozen)에 두고 체크포인트 state 에서 뺀다. | `agent-server/app/graph/state.py` |
| MCP 는 `X-User-Id`/`X-Env`/`X-Trace-Id` 헤더로 컨텍스트를 받고, 없으면 `MISSING_CONTEXT`. userId 는 tool 파라미터가 아니다. | `mcp-server/app/auth/context.py` |
| MCP `env` 표기는 `real`/`demo`. AAD 에 들어가므로 표기가 어긋나면 복호화가 `InvalidTag` 로만 실패한다. | 같은 파일, `auth/crypto.py` |
| **agent-server `Env` 는 아직 `prod`/`vps`** 다. | `agent-server/app/schemas.py` |
| MCP 는 주문을 실행하지 않는다. 승인안만 만들고 실제 주문은 Java 가 낸다. | `mcp-server/app/tools/order.py` |
| 승인안은 어디에도 저장되지 않는다(2026-09-07 결정). 만료·env 검증은 **Java 가 실행 직전에** 한다. | 같은 파일 |
| 승인안 TTL 은 3분. | `order.py: DRAFT_TTL` |
| 킬스위치는 Java 도 실행 직전에 다시 확인해야 한다. | `mcp-server/app/guards/trading.py` |
| 타임아웃 예산: Java 20s > agent 15s > MCP 8s > KIS 2.5s. | `agent-server/app/config.py` |
| BE 에는 세션·소유권 구현이 없다 (`.java` 파일 2개, `Application`/`ApplicationTests`). | `BE/src/main/java/...` |
| 저장소 어디에도 브로커 선택·큐 이름·MQ 설정이 없다. | 리포지토리 전역 검색 |

### env 표기 정렬 (Task 130 과의 관계)

이 계약은 **목표 표기인 `real`/`demo`** 로 쓴다. MCP 가 이미 그 값을 쓰고, 그
값이 그대로 헤더로 나가야 하기 때문이다.

| | 현재 (5d579c7) | 이 계약이 가정하는 상태 |
| --- | --- | --- |
| MCP | `real` / `demo` | 동일 |
| agent-server | `prod` / `vps` | `real` / `demo` (Task 130 이 정렬) |
| MQ 계약 | — | `real` / `demo` |

Task 130 이 들어오기 전에는 소비자가 `session.env` 를 `AgentRequest.env` 로
그대로 넘길 수 없다(`prod`→`real`, `vps`→`demo` 매핑이 필요). 검증기가 이
차이를 NOTE 로 잡아 준다(§15). **이 문서가 130 을 대신하지 않는다.**

---

## 2. 메시지 봉투

논리 이름만 쓴다. 실제 큐·익스체인지 이름은 정해지지 않았다(§14 OPEN-1).

```
BE --(<agent-request>)--> agent-server 소비자 --> orchestrator.run()
BE <--(<agent-response>)-- agent-server 발행자
                 실패 --> <agent-dlq>
```

스키마: `schemas/agent-request.v0.1.schema.json`,
`schemas/agent-response.v0.1.schema.json`,
`schemas/session-binding.v0.1.schema.json`,
`schemas/order-approval.v0.1.schema.json`.

### 요청

```json
{
  "schemaVersion": "0.1.0",
  "requestId": "3c1f7d80-2a55-4f19-8c3e-11d9b6e4a007",
  "correlationId": "3c1f7d80-2a55-4f19-8c3e-11d9b6e4a007",
  "traceId": "b7c1d2e3f4a5-r2",
  "issuedAt": "2026-09-09T14:05:02+09:00",
  "deadlineAt": "2026-09-09T14:05:22+09:00",
  "attempt": 2,
  "session": {
    "userId": "u_10482",
    "chatId": "chat_5f2c9a",
    "threadId": "9b2e5c77-0f41-4a6d-b8c2-7e1d3f905a48",
    "env": "demo"
  },
  "payload": { "message": "삼성전자 1주 지정가 71000원에 사줘" }
}
```

`AgentRequest` 매핑 — **`orchestrator.run()` 시그니처는 그대로 둔다.**

| 봉투 | AgentRequest |
| --- | --- |
| `payload.message` | `message` |
| `session.userId` | `user_id` |
| `session.env` | `env` |
| `traceId` | `trace_id` |
| `session.threadId` | `thread_id` |

### 응답

```json
{
  "schemaVersion": "0.1.0",
  "requestId": "3c1f7d80-...",
  "correlationId": "3c1f7d80-...",
  "traceId": "b7c1d2e3f4a5-r2",
  "producedAt": "2026-09-09T14:05:09+09:00",
  "attempt": 2,
  "replayed": false,
  "session": { "userId": "...", "chatId": "...", "threadId": "...", "env": "demo" },
  "status": "ok",
  "result": { "reply": "...", "approval": { } },
  "error": null
}
```

- `status: "ok"` 이면 `result` 가 있고 `error` 는 null. 반대도 마찬가지.
  둘을 동시에 싣지 않는다(스키마가 막는다).
- 응답의 `session.threadId` 는 **항상 채워진다.** 요청이 null 이었으면
  `orchestrator` 가 만든 값이다. BE 는 이 값을 `chatId` 에 저장해 다음 턴에
  되돌려준다.
- 예시 전체는 `examples/`, 거절돼야 하는 형태는 `examples/invalid/` 에 있다.

---

## 3. 식별자와 재시도 안정성

| 식별자 | 생성 | 같은 논리 요청을 재전송할 때 | 용도 |
| --- | --- | --- | --- |
| `requestId` | BE, 논리 요청당 1회 | **동일** (필수) | 중복 제거 키. 결과 보존 키. |
| `correlationId` | BE | **동일** | 응답 상관. `requestId` 와 같은 값 권장(PROPOSED) — 값을 따로 굴리면 재시도마다 상관 키가 바뀐다. |
| `attempt` | BE | 1씩 증가 | 관측·DLQ 판단. 계약 의미는 없다. |
| `traceId` | BE | 새 값 권장 (PROPOSED) | 관측 전용. **유일성 없음, 상관/중복 제거에 쓰지 않는다.** |
| 브로커 messageId | 브로커/발행 | 발행마다 새 값, 브로커 재전달 시 동일할 수 있음 (브로커 의존, OPEN) | 계약이 의존하지 않는다. |
| `session.chatId` | BE | **동일** | 대화방 정체성. |
| `session.threadId` | BE 가 결정 (없으면 agent 가 생성) | **동일** | 체크포인트 키. |
| `session.userId` / `session.env` | BE | **동일** | 신뢰 컨텍스트 → MCP 헤더. |

### ⚠️ `threadId: null` 은 재시도에 안전하지 않다 (근거)

`orchestrator.run()` 은 `thread_id` 가 없으면 `uuid4()` 로 만든다. 같은
`requestId` 를 `threadId: null` 로 두 번 보내면 **서로 다른 스레드 두 개**가
생기고 대화가 갈라진다. 그래서:

- BE 는 `chatId` 마다 `threadId` 를 먼저 확정·저장한 뒤 발행하는 것을 권장한다
  (PROPOSED).
- `threadId: null` 은 **첫 턴에서만** 허용하고, 그 요청은 재시도 대상에서
  제외하거나(권장), 재시도하려면 첫 응답에서 받은 `threadId` 를 채워 보낸다.

---

## 4. 소유권 — 무엇을 증명하고 무엇을 증명하지 않는가

MQ 에는 HTTP 헤더가 없다(`auth/context.py` 주석). 정체성은 payload 에 실려
오고, **payload 는 스스로를 증명하지 못한다.** 그래서 층을 나눈다.

1. **인증된 발행자.** `<agent-request>` 에 발행할 수 있는 주체는 BE 하나다.
   브로커 자격증명·vhost·ACL 로 강제한다 — 방식은 PROPOSED, 브로커가 정해지지
   않아 세부는 OPEN(§14 OPEN-1).
   *이 층이 무너지면 아래 어떤 검사도 소용없다.* 아무나 발행할 수 있으면
   임의의 `userId` 로 남의 대화를 읽을 수 있다.
2. **BE 의 소유권 검증.** BE 는 발행 전에, 그리고 체크포인트에 닿는 어떤
   동작보다 먼저, 인증된 최종 사용자가 `chatId`(및 그에 묶인 `threadId`)의
   소유자인지 확인한다. **이 검사만이 소유권을 증명한다.**
3. **내부 세션 결속.** `session = {userId, chatId, threadId, env}` 는 BE 가
   검증한 결과를 옮겨 적은 것이다. 소비자는 이 조합의 일관성만 확인한다
   (§5) — **결속 일치는 소유권 증명이 아니다.** 사고(잘못된 threadId 재사용,
   환경 혼선)를 막는 방어선이지 인증이 아니다.

agent-server 는 소유권을 검증하지 않는다. 할 수 없다 — 사용자 인증 정보를
가지고 있지 않다. 이 비보증을 계약에 명시한다.

---

## 5. 세션 결속과 체크포인트 접근

`threadId` 로 체크포인트를 읽는다는 것은 곧 **그 대화의 전체 이력을 읽는다**는
뜻이다. 그래서 접근 전에 결속을 확인한다.

- 소비자는 `threadId ↔ (userId, chatId, env)` 결속을 기록하고, 요청의 결속이
  기록과 다르면 실행하지 않고 `SESSION_BINDING_MISMATCH` 로 거절한다
  (PROPOSED). 결속 기록의 저장 위치는 OPEN(§14 OPEN-3).
- **`env` 를 결속에 넣는 이유:** `real` 과 `demo` 는 다른 계좌다. 같은 스레드를
  두 환경이 공유하면 모의 대화 맥락에서 실계좌 승인안이 나온다. 환경이 다르면
  스레드도 다르다.
- 결속은 소비자 쪽 방어선일 뿐이다. 앞단에서 BE 가 이미 소유권을 검증했다는
  전제가 깨지면 결속은 아무것도 막지 못한다(§4).

---

## 6. 신뢰 컨텍스트와 LLM 입력의 분리 (근거)

이미 코드가 이 구조다. 계약은 그것을 MQ 경계까지 끌어올린다.

- `RequestContext` 는 frozen dataclass 이고 `GraphState` 에 들어가지 않는다
  (`graph/state.py`). 체크포인트에 남지 않으므로 이전 사용자 정보가 다음 요청에
  섞이지 않는다.
- MCP 는 `userId` 를 tool 파라미터가 아니라 헤더로 받는다
  (`auth/context.py`) — LLM 이 조작할 수 있는 값을 인증에 쓰지 않는다.

계약 규칙:

| | 자리 | 성질 |
| --- | --- | --- |
| `payload.message` | LLM 입력 | **신뢰하지 않음.** 프롬프트 인젝션 가능성을 항상 가정한다. |
| `session.*`, `traceId` | `RequestContext` 로만 | 불변. 프롬프트·메시지 목록·체크포인트에 넣지 않는다. |

`payload` 는 `message` 하나만 받는다(스키마 `additionalProperties: false`).
`payload.userId` 같은 필드를 추가하는 순간 신뢰 컨텍스트가 LLM 이 읽는 자리로
내려온다. 검증기가 이 규칙을 감시한다(`examples/invalid/request.identity-in-message.json`).

---

## 7. 주문 승인안 통과 규칙

`result.approval` 은 MCP `create_order_draft` 의 `data` 를 **camelCase 그대로**
옮긴 것이다(`schemas/order-approval.v0.1.schema.json`).

- **숫자를 다시 계산하거나 반올림하지 않는다.** `order.py` 의 tool docstring 이
  LLM 에게 요구하는 규칙이고, 전송 계층에도 그대로 적용한다. 재직렬화 과정에서
  `estimatedAmount`/`worstCaseAmount`/`profitLossRate` 를 건드리지 않는다.
- **`warnings[]` 는 버리지 않는다.** 시장가 경고, 전량 매도 수량 고지가 여기
  들어간다. 사용자에게 보여줄 책임은 BE/FE 다.
- **`expiresAt` 은 발급 +3분**(`DRAFT_TTL`). 만료·`env` 일치·킬스위치는
  **Java 가 실행 직전에 다시** 검증한다(`order.py`, `guards/trading.py` 주석).
  MQ 계약은 값을 나를 뿐 만료를 강제하지 않는다.
- **지정가/시장가 불변식**은 스키마가 강제한다 —
  `LIMIT` 이면 `price` 필수, `MARKET` 이면 `price` 는 null 이고
  `isEstimate: true`, `referencePrice`/`worstCaseAmount` 가 채워진다
  (`OrderApproval.validate_order_price` 와 동일).
- **실제 주문 실행은 Java 만 한다.** AI 경로(agent-server·MCP)는 주문을 내지
  않는다. 이 계약의 어떤 메시지도 주문 실행을 지시하지 않는다.
- **승인안은 아무도 저장하지 않는다**(2026-09-07 결정). 응답 메시지가 유실되면
  그 승인안은 복구할 수 없고 사용자가 다시 요청해야 한다. **BE 가 받은 값을
  저장하지 않으면 그 값은 세상에서 사라진다.**
- `create_order_draft` 는 `originUtterance` 를 만들지만
  `OrderApproval` 에 필드가 없어 agent-server 에서 버려진다. 감사 목적으로
  필요하면 별도 결정이 필요하다 — OPEN(§14 OPEN-6).

---

## 8. 전달 보장 · ack/발행 실패 창 · 중복 제거

### 보장 수준

**at-least-once.** exactly-once 가 아니다. 아래 창이 남아 있고, 중복 제거
저장소도 아직 정해지지 않았다.

### 커밋 순서 (PROPOSED)

```
① 그래프 실행  →  ② 결과를 requestId 키로 저장  →  ③ 응답 발행  →  ④ ack
```

수동 ack 이고, 발행 확인(publisher confirm 또는 동등물)을 받은 뒤 ack 한다.

### 남는 실패 창

| 창 | 언제 | 결과 | 완화 |
| --- | --- | --- | --- |
| **W1 ack 유실** | ③ 성공 후 ④ 전에 죽음 | 재전달 → 중복 처리 | ②의 저장된 결과를 찾아 `replayed: true` 로 **재실행 없이** 재발행 |
| **W2 발행 실패** | ② 성공, ③ 실패 | BE 는 응답을 못 받음 | 재전달 시 ②에서 찾아 재발행. BE 재시도도 같은 곳에 걸린다 |
| **W3 in-flight 불확실** | ① 도중 죽음 | MCP 조회가 나갔는지 아무도 모른다 | **완화 불가.** 아래 참고 |

### W3 을 감수하는 근거와 그 한계

AI 경로에서 ① 의 부작용은 **KIS 조회와 승인안 발급**뿐이다 — 주문은 나가지
않는다(`order.py`). 그래서 재실행의 최악은 승인안 중복 발급이고, 이는 BE 가
`requestId` 기준으로 최신 `approvalId` 만 유효 처리하면 수습된다.

**이 논거를 Java 의 주문 실행 경로로 옮기면 안 된다.** 거기는 재실행이 곧
중복 주문이고, 이 문서는 그 경로를 다루지 않는다.

### 중복 제거와 결과 보존 (PROPOSED)

- 키: `requestId`. `traceId` 나 브로커 messageId 를 쓰지 않는다(§3).
- 값: 최종 응답 봉투 전체. 재전달 시 그대로 재발행한다.
- 재발행 시 `replayed: true` 로 표시하고 `attempt` 는 그 전달의 값으로 갱신한다.
  `producedAt` 도 갱신한다. **`result` 는 그대로 둔다** — 특히 승인안의
  `expiresAt` 은 최초 발급 시각 기준이라 재발행 시점에는 이미 만료됐을 수 있다.
  Java 가 실행 직전에 만료를 다시 보므로(§7) 위험하지 않지만, BE 는 만료된
  승인안을 승인 UI 에 그리지 않아야 한다.
- TTL: 최소 `최대 시도 수 × deadline`, 권장 **30분**(승인안 3분 만료와 BE
  재시도 창을 넉넉히 덮는다) — PROPOSED.
- 저장소: **OPEN(§14 OPEN-3).** MCP 는 Redis 를 읽기만 한다는 결정이 있으므로
  (`mcp-server/app/config.py`), AI 쪽에서 Redis 에 쓰기를 시작하는 것은 새
  결정이다.

---

## 9. 같은 세션 직렬화

**규칙: `threadId` 당 in-flight 요청은 1건.**

근거: `orchestrator` 는 프로세스 전역 `InMemorySaver` 하나를 쓴다. 같은
`thread_id` 로 두 실행이 동시에 들어가면 체크포인트 쓰기가 엇갈려 한 턴이 조용히
사라질 수 있다.

수단 (PROPOSED):

1. **BE 측 게이트** — `chatId` 당 직전 응답을 받거나 `deadlineAt` 이 지나기
   전에는 다음 요청을 발행하지 않는다. 이것이 1차 방어선이다.
2. **소비자 측 락** — `threadId` 단위 프로세스 내 락. 이미 실행 중이면
   `SESSION_BUSY`(retryable=true)로 즉시 거절한다. 조용히 병렬로 실행하지 않는다.
3. **다중 인스턴스** — 2번은 프로세스 안에서만 유효하다. 인스턴스가 둘 이상이면
   브로커 키 기반 파티셔닝(예: `chatId` 파티션 키)이나 세션 어피니티가 필요하다.
   브로커에 달려 있다 — OPEN(§14 OPEN-1).

### ⚠️ InMemorySaver 는 다중 인스턴스를 견디지 못한다 (근거)

`InMemorySaver` 는 프로세스 로컬이고 비영속이다. agent-server 를 2개 이상 띄우면
같은 세션이 다른 프로세스로 가는 순간 대화 이력이 사라진다. 재시작해도 사라진다.

이 계약은 **"단일 인스턴스" 또는 "영속 체크포인터 도입"** 중 하나를 전제로
한다. 어느 쪽인지는 OPEN(§14 OPEN-2)이며, 이 문서가 정하지 않는다.

---

## 10. 마감 · 재시도 · DLQ

### 마감

기존 예산은 Java 20s > agent 15s > MCP 8s > KIS 2.5s 다(`config.py`). **큐
대기 시간은 이 예산에 자리가 없다.** 그래서 요청이 절대 시각 `deadlineAt` 을
싣는다.

- 소비자는 수신 시 `now >= deadlineAt` 이면 **실행하지 않고**
  `DEADLINE_EXCEEDED`(retryable=false)로 응답한 뒤 ack 한다. 이미 사용자가
  포기한 요청으로 KIS 를 부르지 않는다.
- 남은 예산이 agent 예산(15s)보다 짧으면 남은 시간으로 줄여 잡는 것을 권장한다.
  `orchestrator.run()` 시그니처를 바꾸지 않는 범위에서 소비자가 감싼다 —
  구현은 Task 127/128 몫.
- 권장 `deadlineAt = issuedAt + 20s` (BE 예산과 정렬) — PROPOSED.

### 재시도

- **재시도는 BE 만 한다.** 소비자는 자기 판단으로 재발행하지 않는다.
- 최대 3회(최초 1 + 재시도 2), 백오프 1s / 4s + 지터 — PROPOSED.
- **응답을 받은 요청은 재시도하지 않는다.** 예외: `error.retryable == true`.
- **주문 초안 요청의 재시도는 승인안을 중복 발급할 수 있다.** 같은 `requestId`
  에서 나중에 받은 승인안이 정본이고, 앞선 `approvalId` 는 BE 가 무효로
  처리해야 한다. MCP 가 승인안을 저장하지 않으므로 무효화는 BE 밖에 못 한다(§7).

### DLQ

| 상황 | 처리 |
| --- | --- |
| 스키마 위반 / 파싱 불가 | **재시도 없이 즉시 DLQ.** 포이즌 메시지다. |
| `schemaVersion` major 미지원 | 즉시 DLQ (`UNSUPPORTED_VERSION`) |
| 최대 시도 초과 | DLQ |
| 실행 중 예기치 못한 예외 | 결과 저장 후 `INTERNAL` 응답. 반복되면 DLQ |

DLQ 메시지에는 원본 봉투 + 사유 + 마지막 오류를 붙인다(PROPOSED). **큐·DLQ 의
실제 이름은 이 문서에서 정하지 않는다** — 논리 이름 `<agent-request>` /
`<agent-response>` / `<agent-dlq>` 만 쓴다(§14 OPEN-1).

---

## 11. 오류

`error` 는 MCP 봉투와 같은 모양이다 — `{code, message, retryable}`
(`mcp-server/app/envelope.py`). 읽는 쪽이 두 가지 오류 모양을 배우지 않아도 된다.

| code | retryable | 뜻 |
| --- | --- | --- |
| `SCHEMA_INVALID` | false | 봉투가 스키마를 어겼다. DLQ 로도 간다. |
| `UNSUPPORTED_VERSION` | false | 모르는 `schemaVersion`. |
| `SESSION_BINDING_MISMATCH` | false | 결속 불일치(§5). 실행하지 않았다. |
| `DEADLINE_EXCEEDED` | false | 마감이 지나 실행하지 않았다. |
| `SESSION_BUSY` | true | 같은 스레드가 실행 중(§9). 백오프 후 재시도. |
| `INTERNAL` | false | 그 밖의 소비자 오류. |

### ⚠️ agent 내부 열화는 오류가 아니다 (근거)

`orchestrator.run()` 은 타임아웃·MCP 장애에서 **예외를 던지지 않고**
한국어 안내문을 `reply` 에 담아 정상 반환한다
(`TIMEOUT_REPLY`, `MCP_UNAVAILABLE_REPLY`). 그래서 이 계약에서도 그 경우는
`status: "ok"` + 안내 `reply` 로 나간다. 소비자는 지금 API 로는 열화 여부를
구분할 수 없다.

`AgentResult` 에 선택 필드를 더하면 구분할 수 있지만, 그것은 계약 변경이라
이 문서가 정하지 않는다 — OPEN(§14 OPEN-5).

---

## 12. 체크포인트 복구 · 보존 · 삭제

**베이스라인(근거):** `InMemorySaver`. 재시작하면 전부 사라진다. 보존 정책도,
삭제 경로도, 삭제 호출도 코드에 없다.

| 항목 | 제안 |
| --- | --- |
| 영속화 | 필요하다. 방식·저장소는 OPEN(§14 OPEN-2). |
| 접근 전 검사 | BE 소유권 검증(§4) → 소비자 결속 확인(§5) 순서. |
| 보존 기간 | 마지막 활동 후 **7일** 후 삭제 — PROPOSED. |
| 삭제 트리거 | 대화 삭제·회원 탈퇴 시 BE 요청. 전달 방식(제어 메시지 vs 관리 API)은 OPEN(§14 OPEN-4). |
| 복구 | 체크포인트가 사라졌는데 `threadId` 는 살아 있으면, 응답은 정상인데 맥락만 빈 대화가 된다. 소비자는 현재 API 로 이를 구분할 수 없다 — OPEN(§14 OPEN-5). |

---

## 13. 책임 매트릭스

### 팀별

| 항목 | BE(Java) | agent-server | MCP | Infra |
| --- | --- | --- | --- | --- |
| 발행자 인증·ACL | 소유 | — | — | 소유 |
| 사용자 소유권 검증 | **소유** | — | — | — |
| `requestId`/`correlationId` 발급 | 소유 | 되돌려줌 | — | — |
| `threadId` 확정·보관 | 소유 | 없으면 생성 | — | — |
| 세션 결속 확인 | 발행 전 | 실행 전 | — | — |
| 중복 제거·결과 보존 | 응답측 멱등 | **소유** | — | 저장소 |
| 같은 세션 직렬화 | 게이트 | 락 | — | 파티셔닝 |
| 마감 설정 | **소유** | 준수 | — | — |
| 재시도 | **소유** | 하지 않음 | — | — |
| DLQ 운영 | 소비 | 발행 | — | 소유 |
| 승인안 저장·만료 재검증·킬스위치 재확인 | **소유** | 통과만 | 발급만 | — |
| 실제 주문 실행 | **소유(유일)** | 안 함 | 안 함 | — |
| 체크포인트 보존·삭제 | 삭제 요청 | 실행 | — | 저장소 |

### 이 문서 → Task 127 / 128 (PROPOSED)

127/128 의 공식 제목을 확인하지 않았으므로 **절 단위 매핑만** 제안한다.
배정은 코디네이터·사용자가 정한다.

| 절 | 내용 | 제안 |
| --- | --- | --- |
| §2, §3 | 봉투·식별자 파싱, `AgentRequest` 매핑, 응답 조립 | Task 127 |
| §6 | 신뢰 컨텍스트 분리 유지(코드에 이미 있음, 소비자에서 재확인) | Task 127 |
| §7 | 승인안 통과(무가공) | Task 127 |
| §10 마감 | `deadlineAt` 준수·조기 중단 | Task 127 |
| §11 | 오류 코드 매핑, DLQ 라우팅 | Task 127 |
| §5 | 세션 결속 기록·확인 | Task 128 |
| §8 | ack 정책, 중복 제거, 결과 보존, `replayed` | Task 128 |
| §9 | 같은 세션 직렬화, `SESSION_BUSY` | Task 128 |
| §12 | 체크포인트 영속·보존·삭제 | Task 128 + OPEN |
| §1 env | `prod/vps` → `real/demo` 정렬 | **Task 130** (이 문서 밖) |
| §4 발행자 인증, BE 소유권 검증 | | **BE Task** (이 문서 밖) |

---

## 14. 미결 (OPEN — 승인 없이 확정된 것으로 옮기지 않는다)

| # | 미결 | 왜 여기서 못 정하나 |
| --- | --- | --- |
| OPEN-1 | **브로커·토폴로지·큐 이름·ACL** | 리포지토리에 선택의 흔적이 전혀 없다. 순서 보장·파티셔닝·재전달 의미가 브로커마다 달라 §8·§9 의 세부가 여기에 걸려 있다. Infra/BE 결정. |
| OPEN-2 | **체크포인터 영속화와 인스턴스 수** | 지금은 `InMemorySaver` 다. 다중 인스턴스를 쓸지, 어떤 저장소를 쓸지에 따라 §9·§12 가 달라진다. |
| OPEN-3 | **중복 제거·세션 결속 저장소 소유** | MCP 는 Redis 읽기 전용이라는 결정이 있다. AI 가 쓰기를 시작할지, BE 가 소유할지 미정. |
| OPEN-4 | **체크포인트 삭제 요청 경로** | 제어 메시지 / 관리 API / 배치 중 무엇인지 미정. |
| OPEN-5 | **열화·이력 소실을 응답에서 구분할지** | `AgentResult` 에 선택 필드를 더하는 계약 변경이라 승인이 필요하다. |
| OPEN-6 | **`originUtterance` 보존 여부** | MCP 는 만들지만 `OrderApproval` 이 버린다. 감사 요구가 있는지 미확인. |
| OPEN-7 | **일일 주문 건수 상한의 주체** | `guards/trading.py` 가 "실제 실행 건수는 Java 가 정확하다, 담당 협의 필요"로 남겨 둔 항목. |

이 미결들은 **문서 작성을 막지 않는다.** 각 절의 권장값은 미결이 어느 쪽으로
결정되든 의미가 유지되도록 썼고, 브로커·저장소에 의존하는 부분만 위 표로 뺐다.

---

## 15. 검증

```
python AI/contracts/validate_contracts.py
# jsonschema 가 없으면
uv run --with jsonschema AI/contracts/validate_contracts.py
```

두 가지를 본다.

1. **스키마 ↔ 예시** — `examples/` 는 전부 통과, `examples/invalid/` 는 전부
   거절돼야 한다. 거절 예시를 함께 돌리지 않으면 스키마가 느슨해진 것을
   눈치채지 못한다.
2. **계약 ↔ 코드 드리프트** — `agent-server/app/schemas.py` 와
   `mcp-server/app/auth/context.py` 를 AST 로 읽어 대조한다(import 하지 않으므로
   의존성이 없다). `AgentRequest`/`AgentResult`/`OrderApproval` 필드가 봉투에
   전부 자리가 있는지, `payload` 가 `message` 만 담는지, `env` 표기가 MCP 와
   같은지 확인한다.

브로커에도 실제 KIS 에도 붙지 않는다. 순수 파일 검증이다.

`5d579c7` 기준 실행 결과: 예시 14건(통과해야 하는 7 · 거절돼야 하는 7) 전부
기대대로, 드리프트 검사 통과,
NOTE 1건 — agent-server `Env` 가 아직 `prod`/`vps` 라 MCP 와 다르다(Task 130 대기).
