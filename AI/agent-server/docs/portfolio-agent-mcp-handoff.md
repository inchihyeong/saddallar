# 포트폴리오 Agent 구현 및 MCP 계좌 Tool 전달사항

> 대상: 포트폴리오 분석 Agent 하위 작업 S15P21D103-97~102  
> AI 작업 범위: `AI/agent-server/`  
> MCP 작업 범위: `AI/mcp-server/` — 이 작업에서는 읽기만 했으며 변경하지 않음

## 1. 작업 결과와 담당 구분

| 순서 | 하위 작업 | 처리 결과 | 담당 |
| --- | --- | --- | --- |
| 1 | 포트폴리오 Intent 정의 | `BALANCE`, `HOLDINGS`, `ANALYSIS`, `UNKNOWN` 구조화 Intent 적용 | AI Agent |
| 2 | MCP 계좌 Tool 보정 | 코드 변경 제외, 아래 계약 및 확인사항만 전달 | MCP |
| 3 | Intent별 Tool Binding | Intent마다 계좌 Tool 하나를 코드가 직접 호출, `UNKNOWN`은 호출하지 않음 | AI Agent |
| 4 | LLM 계산 방지 Guardrail | Intent 분류 뒤 LLM 미사용, Tool 결과 검증 및 결정적 렌더링 적용 | AI Agent |
| 5 | 포트폴리오 분석 Prompt | Intent 분류 Prompt에 종목명·종목코드 추측 금지 규칙 적용 | AI Agent |
| 6 | 포트폴리오 Agent 단위 테스트 | Intent, Tool 호출, Guardrail, 다중 턴 그래프, MCP adapter 응답 형식 테스트 추가 | AI Agent |

## 2. Agent 처리 흐름

```text
router
  → portfolio_guardrail (LLM으로 Intent 추출)
    ├─ UNKNOWN → portfolio_guardrail_reply: 안내 후 종료(Tool 호출 없음)
    └─ BALANCE / HOLDINGS / ANALYSIS
         → portfolio_tool_call (Intent에 대응하는 Tool 호출을 코드로 생성)
           → portfolio_tools (MCP Tool 한 번 실행)
             → portfolio_result_guardrail
                  Tool 이름·필드·타입 검증, 표시할 수치 확정, 구성 신호 추출
               ├─ ANALYSIS + 보유 종목 있음
               │    → portfolio_narrative (구성 신호만으로 정성 설명 생성)
               │      → portfolio_render → 종료
               └─ 그 외 → portfolio_render → 종료
```

Intent와 Tool의 대응 관계는 다음과 같다.

| Intent | 호출 Tool | 용도 |
| --- | --- | --- |
| `BALANCE` | `get_account_balance` | 예수금, 결제 예정 금액, 계좌 총액, 순자산 |
| `HOLDINGS` | `get_holdings` | 전체 또는 특정 보유 종목 |
| `ANALYSIS` | `analyze_portfolio` | 종목·현금 비중, 전체 손익률, 최고·최저 수익 종목 |
| `UNKNOWN` | 없음 | 사용자에게 요청 구체화 안내 |

Intent 분류 뒤에는 LLM을 호출하지 않는다. 세 계좌 Tool은 사용자 입력 인자가 없어 LLM이
정할 값이 없고, LLM이 Tool 호출을 결정하게 하면 다음 문제가 생길 수 있기 때문이다.

- Tool을 호출하지 않고 만든 계좌 수치가 대화 기록에 남아 이후 턴의 입력으로 재사용된다.
- Tool을 여러 번 호출한 응답을 차단하면 ToolMessage가 없는 `tool_calls`가 체크포인트에
  남아, 이후 턴에서 OpenAI 호환 API가 메시지 순서 오류로 요청을 거부한다.

금액·수량·비중·손익·수익률은 MCP가 반환한 값을 문자열 형식으로만 바꾸어 표시하며,
합산·차감·곱셈·나눗셈·반올림은 수행하지 않는다.

실패는 사용자 문구와 분리해 `portfolio_error` 상태에 코드로 남기고 로그에 기록한다.
MCP 파트에서 장애를 추적할 때는 다음 코드로 원인을 구분할 수 있다.

| 코드 | 의미 | 사용자에게 보이는 문구 |
| --- | --- | --- |
| `INTENT_FAILED` | Intent 구조화 출력이 계약을 벗어남 | Agent 안내 문구 |
| `TOOL_REQUIRED` | Tool 결과의 필드 누락, 타입 불일치 또는 파싱 실패 | Agent 안내 문구 |
| `TOOL_MISMATCH` | 요청한 Intent와 다른 Tool의 결과가 도착 | Agent 안내 문구 |
| `TOOL_FAILED` | MCP가 `{"ok": false}` 봉투로 실패를 반환 | MCP의 `error.message` |
| `NARRATIVE_FAILED` | 정성 설명 생성 실패 | 검증된 수치 + 설명 누락 안내 |

`TOOL_FAILED`만 MCP가 보낸 문구를 그대로 사용자에게 전달하므로, `error.message`에
계좌번호·토큰·원본 증권사 응답이 섞이면 그대로 노출된다. `NARRATIVE_FAILED`는 검증된
수치를 이미 표시한 뒤이므로 설명만 빼고 결과는 그대로 보여준다.

### 2.1 ANALYSIS 정성 설명

`analyze_portfolio` 결과가 검증을 통과하고 보유 종목이 있으면, 집계 수치 뒤에 구성에 대한
정성 설명을 덧붙인다. MCP를 한 번 더 호출하지 않으며 같은 응답만 재사용한다.

설명 모델에는 금액·비중·수익률을 넘기지 않고, 코드가 뽑은 라벨만 넘긴다.

| 신호 | 산출 방식 |
| --- | --- |
| `position_count_band` | `positions` 개수를 임계값과 비교 |
| `top_weight_band` | 최대 `weight` 하나를 임계값과 비교 |
| `heavy_position_band` | `weight`가 기준 이상인 종목 **개수**를 셈 |
| `cash_band` | `cashRatio`를 임계값과 비교 |
| `overall_result` | `totalProfitLoss`의 **부호** |
| `spread` | `topGainer`·`topLoser`의 `profitLossRate` **부호** |

모두 MCP가 계산해 둔 값 하나를 비교하거나 개수를 센 결과이며, 비중·손익·수익률을 더하거나
빼서 만든 값은 없다. 따라서 §2의 "합산·차감·곱셈·나눗셈·반올림을 하지 않는다"가 그대로
유지된다. 상위 두 종목 비중 합이나 최고·최저 수익률 격차는 덧셈·뺄셈이 필요하므로 쓰지
않았고, 대신 개수와 부호로 같은 성질을 표현한다.

업종·섹터·상관관계는 `analyze_portfolio` 응답에 없으므로 설명에 포함하지 않는다. 섹터
쏠림(예: 반도체 종목 둘이 합쳐 큰 비중)은 현재 구조로 감지할 수 없다. 필요해지면 MCP가
섹터 비중이나 집중도 지표를 함께 반환해야 한다.

## 3. MCP 담당자 전달사항

### 3.1 유지가 필요한 Tool 계약

Agent는 현재 MCP의 다음 계약을 기준으로 구현되어 있다.

#### `get_account_balance`

- 입력: 사용자 입력 인자 없음(MCP `ctx`는 런타임 주입)
- 성공 `data`의 필수 숫자 필드:
  - `cash`
  - `settlementD1`
  - `settlementD2`
  - `totalEvalAmount`
  - `totalPurchaseAmount`
  - `totalProfitLoss`
  - `netAssetAmount`
- `cash`는 예수금이며 실제 주문 가능 금액으로 간주하지 않는다.

#### `get_holdings`

- 입력: 사용자 입력 인자 없음(MCP `ctx`는 런타임 주입)
- 성공 `data.holdings`: 배열
- 각 항목에서 Agent가 사용하는 필드:
  - 식별: `symbol`, `name`
  - 숫자: `qty`, `sellableQty`, `avgPrice`, `currentPrice`, `evalAmount`,
    `profitLoss`, `profitLossRate`
- 빈 배열은 오류가 아니라 정상적인 미보유 상태로 처리한다.
- 특정 종목 요청도 전체 배열을 받은 뒤, 사용자가 말한 `name`과 `symbol`이 모두 정확히
  일치하는 항목만 선택한다. Agent는 종목명을 추측하거나 유사 문자열로 보정하지 않는다.
- 일치하는 항목이 없거나 `name`과 `symbol`이 서로 다른 종목을 가리키면 미보유로 단정하지
  않고, 안내 문구와 함께 전체 보유 종목을 표시한다.

#### `analyze_portfolio`

- 입력: 사용자 입력 인자 없음(MCP `ctx`는 런타임 주입)
- 성공 `data`의 필수 숫자 필드:
  - `totalEvalAmount`, `cash`, `cashRatio`
  - `totalProfitLoss`, `totalProfitLossRate`
  - `positionCount`
- `positions` 항목에서 Agent가 사용하는 필드:
  - `symbol`, `name`, `weight`, `evalAmount`, `profitLoss`, `profitLossRate`
- `topGainer`, `topLoser`는 `null` 또는 `positions`와 같은 형태의 객체로 처리한다.
  둘이 같은 객체(보유 종목 1개)면 한 줄로 표시한다.
- 모든 비중·손익·수익률·순위 계산의 정본은 MCP 결과다.

### 3.2 공통 응답 계약

```json
{
  "ok": true,
  "data": {}
}
```

```json
{
  "ok": false,
  "error": {
    "code": "ERROR_CODE",
    "message": "사용자에게 표시 가능한 안전한 메시지",
    "retryable": false
  }
}
```

- 숫자 필드는 JSON number로 반환해야 하며 숫자 문자열 또는 `null`로 바꾸지 않는다.
- 필드명을 변경하거나 제거하면 Agent Guardrail은 불완전한 결과로 보고 표시를 중단한다.
- 실패 시 `error.message`는 계좌번호, 토큰, 원본 증권사 응답 등 민감정보를 포함하지
  않아야 한다.

### 3.3 MCP 파트에서 확인할 사항

- [ ] 세 Tool이 `tools/list`에 정확한 이름으로 항상 노출되는지
- [ ] Tool의 `ctx`가 LLM 입력 스키마에 노출되지 않는지
- [ ] 성공·실패 envelope가 세 Tool에서 동일한지
- [ ] 모든 필수 숫자 필드가 JSON number로 반환되는지
- [ ] 보유 종목이 없을 때 `holdings: []`를 반환하는지
- [ ] `qty`와 `sellableQty`, `cash`와 주문 가능 금액이 혼용되지 않는지
- [ ] 비중·손익·수익률·최고/최저 수익 종목을 MCP에서 계산하는지
- [ ] 0원, 0주, 빈 포트폴리오에서 0 나눗셈이나 누락 필드가 발생하지 않는지
- [ ] KIS 장애·인증 만료·잘못된 계좌 상태가 안전한 오류 envelope로 변환되는지
- [ ] `totalProfitLossRate`가 Agent 표시("총 평가손익: X원 (Y%)")와 같은 평가손익 기준
  수익률인지. 현재 KIS `asst_icdc_erng_rt`(자산증감수익률)를 사용하므로 의미가 다르면
  필드 정의나 원천 필드를 정리해야 한다.

## 4. 통합 테스트 요청

MCP 계좌 Tool 보정이 완료되면 실제 MCP 서버를 연결해 다음을 함께 확인한다.

| 시나리오 | 기대 결과 |
| --- | --- |
| 잔고 조회 | `get_account_balance`만 호출하고 반환 숫자를 그대로 표시 |
| 전체 보유 종목 조회 | `get_holdings`만 호출하고 배열을 그대로 순회해 표시 |
| 특정 보유 종목 조회 | `get_holdings` 결과에서 종목명·종목코드가 모두 일치하는 종목만 표시 |
| 일치하는 보유 종목 없음 | 미보유로 단정하지 않고 안내 문구와 전체 보유 종목 표시 |
| 포트폴리오 분석 | `analyze_portfolio`만 호출하고 MCP 계산값을 그대로 표시 |
| 불명확한 요청 | 계좌 Tool을 호출하지 않고 구체화 요청 |
| 빈 보유 종목 | 오류가 아닌 “보유 종목이 없습니다” 응답 |
| MCP 오류 | `error.message`를 표시하고 성공으로 표현하지 않음 |
| 필수 필드 누락·타입 불일치 | 결과를 표시하지 않고 안전한 재요청 안내 |
| 포트폴리오 조회 뒤 다른 기능 요청 | 이전 턴의 Tool 기록 때문에 LLM 호출이 실패하지 않음 |

## 5. 변경 경계

이번 구현에서는 다음 경계를 지켰다.

- 변경: `AI/agent-server/`의 LangGraph 상태·노드·Prompt·테스트·문서
- 미변경: `AI/mcp-server/`, `AI/contracts/`, `BE/`, `FE/` 및 저장소 공용 파일

MCP Tool의 필드나 의미를 변경해야 한다면 먼저 이 문서의 계약과 Agent 테스트를
함께 검토한 뒤 양쪽 변경을 별도 작업으로 진행해야 한다.
