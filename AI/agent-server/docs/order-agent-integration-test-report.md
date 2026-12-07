# 주문 Agent 통합·장애 시나리오 테스트 결과

> 대상 작업: S15P21D103-132 주문 Agent 통합·장애 시나리오 검증  
> 실행일: 2026-09-10  
> 판정: **agent-server 내부 통합 PASS / 외부 MQ E2E NOT RUN**

## 1. 검증 범위

이번 테스트는 다음 실제 애플리케이션 경계를 하나의 흐름으로 연결했다.

```text
MQ v0.1.0 요청 봉투
  → 요청 스키마 검증
  → 세션 결속
  → orchestrator
  → LangGraph router
  → 주문 Guardrail
  → 주문 Agent
  → Tool 실행
  → 승인안 캡처·확인 응답
  → MQ v0.1.0 응답 봉투
```

라우터·Guardrail·Agent가 반환할 LLM 출력과 MCP Tool 결과만 결정적 test double로
대체했다. MQ handler, 세션 관리자, orchestrator, LangGraph 노드·조건부 간선,
체크포인터, 승인안 캡처 및 응답 직렬화는 실제 코드를 사용했다.

실제 GMS, MCP 서버, 증권사 API 및 브로커에는 접속하지 않았다. 따라서 이 결과를
외부 시스템 end-to-end 검증으로 해석하면 안 된다.

## 2. 실행 시나리오

| ID | 시나리오 | 주요 검증 | 결과 |
| --- | --- | --- | --- |
| IS-01 | ALL 지정가 매도 성공 | `quantity=ALL` → `full_sell=true`, Tool 호출, 승인안 캡처, 결정적 확인 문구, 경고 전달 | PASS |
| IS-02 | ALL 시장가 매수 차단 | 지원하지 않는 전량 매수를 Agent·Tool 실행 전에 Guardrail에서 차단 | PASS |
| IS-03 | 주문 Tool 업무 오류 | 잔액 부족 Tool 응답을 승인안으로 오인하지 않고 안전한 안내 반환 | PASS |
| IS-04 | 다중 턴 슬롯 보완 | 첫 턴의 종목·방향과 두 번째 턴의 수량·주문 유형을 같은 체크포인트 문맥에서 처리 | PASS |
| FS-01 | MCP 초기 연결 실패 | `MCPUnavailableError`를 MQ 오류가 아닌 `status=ok` 안내 응답으로 반환 | PASS |
| FS-02 | Agent timeout | timeout 안내 응답 반환 및 세션 실행 잠금 해제 | PASS |
| FS-03 | 동일 세션 동시 요청 | 첫 요청 실행 중 두 번째 요청을 `SESSION_BUSY`, `retryable=true`로 격리 | PASS |
| FS-04 | 반복 Tool 호출 | 설정된 반복 상한에서 Tool 루프를 중단하고 안전한 재질문 문구 반환 | PASS |

## 3. 회귀 및 정적 검증

실행 명령:

```text
uv run pytest -q
uv run ruff check .
uv run mypy app
```

결과:

- 전체 테스트: **133 passed**
- 신규 통합·장애 시나리오: **8 passed**
- Ruff: **PASS**
- Mypy: **PASS**
- 실패 테스트: 없음
- 경고: 로컬 `.pytest_cache` 경로 생성 경고 1건. 테스트 실행과 판정에는 영향 없음

## 4. 이번 작업에서 실행하지 않은 시나리오

아래 항목은 테스트 누락이 아니라 브로커·저장소·BE 정책이 미확정되어 현재 환경에서
유효하게 재현할 수 없는 시나리오다.

| 보류 항목 | 필요한 선행 결정/환경 |
| --- | --- |
| 실제 요청 consume 및 응답 publish | 브로커 제품, 큐, routing key, 인증정보 |
| publish-confirm 이후 ACK | 브로커별 confirm/ACK 어댑터와 실패 정책 |
| publish 후 ACK 전 consumer crash | 실제 브로커 redelivery와 결과 저장소 |
| poison message의 실제 DLQ 적재 | DLQ 토폴로지와 DLQ 봉투 형식 |
| broker restart/network partition/reconnect | 통합 환경과 장애 주입 방법 |
| 같은 `requestId` 중복 전달 시 `replayed=true` | 중복 제거·결과 저장소와 TTL |
| 다중 agent-server 인스턴스 일관성 | 영속 체크포인터, 공유 결속, 분산 잠금/파티셔닝 |
| 권한 없는 발행자 차단 | 브로커 계정·vhost·ACL |
| BE 사용자·대화 소유권 위조 차단 | BE 인증·DB 통합 환경 |
| 승인 후 실제 주문 직전 재검증 | BE 승인안 저장, 만료·env·kill switch 정책 |
| 대화 삭제·회원 탈퇴 체크포인트 삭제 | 삭제 제어 메시지 또는 관리 API |

세부 합의 항목과 이후 E2E 테스트 목록은
[`order-agent-mq-integration-agreement.md`](./order-agent-mq-integration-agreement.md)에
정리되어 있다.

## 5. 잔여 위험과 배포 조건

- 현재 체크포인트·세션 결속·실행 잠금은 프로세스 메모리 기반이다.
- 현재 중복 `requestId` 결과를 저장하지 않으므로 중복 전달 시 그래프가 재실행된다.
- `replayed`는 현재 항상 `false`다.
- 실제 consumer, publisher, ACK 및 DLQ 어댑터는 구현되어 있지 않다.
- 따라서 브로커 합의 전 배포는 단일 프로세스 내부 기능 검증 용도로만 판단해야 한다.

외부 MQ E2E 완료 판정은 합의 문서의 P0 항목을 확정하고, 실제 어댑터를 구현한 뒤
보류 시나리오를 별도로 통과했을 때 내릴 수 있다.

