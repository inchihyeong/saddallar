# 사달라

**채팅으로 국내 주식을 조회하고 주문을 준비하는 서비스**

사달라는 종목 시세, 시장 뉴스, 보유 자산을 대화 한 곳에서 확인하는 주식 서비스입니다. 사용자는 종목명이나 일상적인 표현으로 질문하고, 연결한 한국투자증권 계좌의 잔고와 보유 종목을 조회할 수 있습니다. 매수·매도 요청을 받으면 AI가 주문 조건을 정리해 승인안을 만들고, 사용자가 내용을 확인해 승인하면 백엔드가 주문을 제출합니다.

## 목차

- [주요 기능](#주요-기능)
- [서비스 아키텍처](#서비스-아키텍처)
- [AI 구현](#ai-구현)
- [검증 및 실행](#검증-및-실행)
- [기술 스택](#기술-스택)
- [Commit Message 규칙](#commit-message-규칙)

## 주요 기능

| 기능 | 제공하는 정보와 동작 | 질문 예시 |
| --- | --- | --- |
| 종목 조회 | 현재가·종가, 기본 정보, 기간별 주가 추세, 증권사 투자의견 | “삼성전자 주식 얼마야?” |
| 시장 동향 | 코스피·코스닥 지수, 상승률·하락률 상위 종목 | “오늘 코스피 어때?” |
| 계좌·포트폴리오 | 예수금, 보유 종목, 평가 수익률, 종목별 비중 | “내 포트폴리오 너무 한쪽에 쏠려 있어?” |
| 뉴스 | 종목·시장·산업 기사 검색, 출처를 포함한 요약, 관련 종목에 미칠 수 있는 영향 설명 | “삼성전자 최신 뉴스 알려줘” |
| 주문 | 매수·매도 승인안 생성, 주문 가능 수량 및 체결·미체결 조회 | “삼성전자 10주 시장가로 사줘” |
| 금융 개념 | PER·PBR·시가총액·시장가 등 주식 용어 설명 | “PER이 뭐야?” |

## 서비스 아키텍처

```mermaid
flowchart TD
    Web["웹 클라이언트"] -->|채팅 및 주문 API| Backend["Spring Boot 백엔드"]
    Backend -->|채팅 알림 SSE| Web
    Backend -->|대화 요청| Kafka["Kafka"]
    Kafka -->|ai.chat.request| Agent["AI 워커 · LangGraph"]
    Agent -->|ai.chat.events| Kafka
    Kafka -->|진행 상태와 결과| Backend
    Agent -->|모델 호출 및 웹 검색| GMS["GMS"]
    Agent -->|도구 호출| MCP["MCP 서버"]
    MCP -->|시세와 계좌 데이터 조회| KIS["한국투자증권 KIS API"]
    Backend -->|사용자가 승인한 주문 제출| KIS
```

백엔드는 채팅과 주문 상태를 관리합니다. AI 워커는 Kafka로 받은 요청을 LangGraph에서 실행하고 진행 상태와 결과를 이벤트로 반환합니다. MCP 서버는 종목·시세·계좌 조회와 주문 승인안 생성을 도구로 제공합니다. 뉴스 검색은 GMS의 웹 검색을 사용합니다.

[AI 이벤트 계약](AI/contracts/README.md) · [배포 및 운영 문서](docs/runtime-deploy-operation.md)

## AI 구현

**담당 기여 · LangGraph 기반 멀티 에이전트 설계 및 구현**

하나의 `StateGraph`에서 라우터가 최근 대화와 현재 요청을 읽고 담당 기능을 선택합니다. 주문 승인안 생성, 종목 분석, 포트폴리오, 뉴스에는 검증과 조회 순서가 정해진 워크플로를 구성했습니다. 시장 동향과 주문 조회에는 도구 결과에 따라 다음 조회를 선택할 수 있는 ReAct 루프를 적용했습니다.

### 요청 라우팅과 상태 관리

```mermaid
flowchart TD
    Input["현재 요청과 최근 대화"] --> Router["의도 라우터"]
    Router --> Order["주문"]
    Router --> Analysis["종목 분석 · 포트폴리오 · 뉴스"]
    Router --> Market["시장 동향"]
    Router --> Guide["금융 개념 · 서비스 안내 · 범위 밖 요청"]
    Order -->|승인안 생성| Draft["조건 검증 → 종목 식별 → 승인안 생성"]
    Order -->|주문 조회| React["반복 횟수를 제한한 ReAct"]
    Market --> React
    Analysis --> Pipeline["기능별 조회 → 결과 검증 → 응답"]
    Guide --> Reply["기초 개념 설명 또는 고정 안내"]
```

- **의도에 따른 분기** · 라우터의 응답을 Pydantic 스키마로 받아 LangGraph 조건부 엣지에 연결합니다. 예를 들어 “삼성전자 살까 고민 중인데 지금 얼마야?”는 실제로 묻는 내용이 가격이므로 종목 조회로 보냅니다.
- **기능별 상태와 도구** · `GraphState`에 메시지와 기능별 의도·조회 결과를 저장합니다. `ToolNode`에는 해당 단계에서 쓰는 MCP 도구만 연결합니다. 주문 종목 식별 단계에는 `search_stock`, 승인안 생성 단계에는 `create_order_draft`를 사용합니다.
- **대화 맥락 복원** · Kafka 워커는 백엔드가 보낸 최근 대화와 현재 발화로 실행 상태를 매번 구성합니다. 개발용 HTTP `/chat`은 `thread_id`와 인메모리 체크포인터로 후속 대화를 이어갑니다. 사용자 ID, 거래 환경, 추적 ID는 `RequestContext`로 전달합니다.

[라우터](AI/agent-server/app/graph/nodes/router.py) · [그래프 구성](AI/agent-server/app/graph/builder.py) · [상태 모델](AI/agent-server/app/graph/state.py) · [MCP 도구 매핑](AI/agent-server/app/clients/mcp.py) · [그래프 실행부](AI/agent-server/app/services/orchestrator.py)

### 주문 승인안과 제출

> 사용자 요청 · “삼성전자 10주 시장가로 사줘”

1. **주문 조건 추출** · 사용자 발화에서 `종목`, `매수·매도`, `수량`, `주문 유형`과 지정가 주문에 필요한 `가격`을 구조화합니다. “삼성전자 사줘”처럼 필수 조건이 빠진 요청은 필요한 항목을 되묻습니다.
2. **종목 식별** · 종목명은 종목 검색 도구로 확인합니다. 여러 후보 중 하나를 확정할 수 없으면 후보를 제시하고 사용자의 선택을 기다립니다.
3. **승인안 생성** · 검증을 통과하면 그래프가 `create_order_draft`를 호출합니다. MCP 서버는 주문 유형에 맞춰 가격과 주문 가능 조건을 확인하고, 수량·예상 주문 금액·만료 시각이 포함된 승인안을 반환합니다. 그래프는 확정된 승인안으로 확인 문구를 만들고 응답의 `approval` 필드에 상세 값을 담습니다.
4. **사용자 승인과 주문 제출** · 사용자가 승인하면 백엔드의 `POST /api/v1/orders`가 `approvalId`를 받아 주문을 제출합니다. 백엔드는 승인안의 스냅샷을 주문에 사용하고, 같은 승인 ID로 들어온 요청의 중복 제출을 방지합니다.

[주문 가드레일](AI/agent-server/app/graph/nodes/order_guardrail.py) · [종목 식별](AI/agent-server/app/graph/nodes/order_identification.py) · [승인안 도구](AI/mcp-server/app/tools/order.py) · [백엔드 주문 실행 계약](docs/order-execution.md)

### 기능별 응답 품질과 모델 호출 제어

| 기능 | 처리 방식 |
| --- | --- |
| 종목 분석 | 종목을 식별한 뒤 요청에 포함된 시세·주가 추세·투자의견을 조회합니다. 가격만 물으면 검증된 시세를 바로 표시하고, 상세 분석에서는 조회 결과를 바탕으로 설명을 추가합니다. |
| 포트폴리오 | 잔고·보유 종목·포트폴리오 분석 의도를 구분해 필요한 계좌 도구 하나를 호출합니다. 분석 요청에서는 보유 종목 비중 등 도구가 반환한 수치를 바탕으로 집중도와 손익을 설명합니다. |
| 뉴스 | 웹 검색 결과에서 기사 URL과 요청 기간을 확인하고 중복을 제거합니다. 기사 정보를 바탕으로 출처가 포함된 요약을 만들고, 영향 분석을 요청한 경우 후속 분석 노드를 실행합니다. |
| 시장 동향·주문 조회 | 모델이 조회 결과를 바탕으로 다음 도구 호출을 결정합니다. ReAct 루프에는 반복 횟수 상한을 적용합니다. |
| 서비스 안내·범위 밖 요청 | 라우팅 후 고정 안내 문구로 응답합니다. 추가 모델 호출과 MCP 조회 없이 종료합니다. |

[종목 결과 검증](AI/agent-server/app/graph/nodes/stock_guardrail.py) · [포트폴리오 도구 선택](AI/agent-server/app/graph/nodes/portfolio_tools.py) · [뉴스 필터](AI/agent-server/app/graph/nodes/news_filter.py) · [일반 안내 응답](AI/agent-server/app/graph/nodes/scope.py)

## 검증 및 실행

| 검증 대상 | 테스트에서 확인하는 동작 | 코드 |
| --- | --- | --- |
| 라우팅 | 일반 안내와 범위 밖 요청이 후속 모델·도구 호출 없이 종료 | [라우터 테스트](AI/agent-server/tests/unit/test_router.py) · [그래프 스모크 테스트](AI/agent-server/tests/unit/test_graph_smoke.py) |
| 주문 승인안 | 필수 조건 누락이나 모호한 종목은 승인안 생성 전에 안내하고, 승인안 생성 성공 시 확인 응답으로 이동 | [주문 그래프 테스트](AI/agent-server/tests/unit/test_order_graph.py) · [그래프 스모크 테스트](AI/agent-server/tests/unit/test_graph_smoke.py) |
| 종목·뉴스 | 가격 조회는 정성 분석 단계를 건너뛰고, 뉴스는 영향 분석 요청에만 후속 분석을 수행 | [종목 그래프 테스트](AI/agent-server/tests/unit/test_stock_graph.py) · [뉴스 그래프 테스트](AI/agent-server/tests/unit/test_news_graph.py) |
| Kafka 워커 | 대화 스냅샷을 순서대로 복원하고, 체크포인터 없이 그래프를 실행해 결과를 반환 | [워커 실행 테스트](AI/agent-server/tests/unit/worker/test_orchestrator_execution.py) |

로컬에서는 MCP를 모의 데이터 모드로 띄우고 개발용 `/chat`에서 시세 조회 흐름을 확인할 수 있습니다. 실행 명령과 요청 예제는 [AI 로컬 실행 가이드](AI/README.md)에 있습니다. 주문 조건을 여러 번에 걸쳐 입력하는 예제는 [대화 시나리오](AI/agent-server/tests/scenarios/chat_scenarios.json)에서 볼 수 있습니다.

## 기술 스택

| 영역 | 기술 | 위치 |
| --- | --- | --- |
| 프런트엔드 | React, TypeScript, Vite | [FE](FE/) |
| 백엔드 | Java, Spring Boot, Spring Data JPA | [BE](BE/) |
| AI 오케스트레이션 | Python, LangGraph, LangChain, Pydantic, FastAPI, GMS | [Agent Server](AI/agent-server/) |
| 금융 데이터 도구 | Model Context Protocol (MCP), Streamable HTTP, 한국투자증권 Open API | [MCP Server](AI/mcp-server/) |
| 메시징·데이터·배포 | Kafka, PostgreSQL, Redis, Docker, k3s, GitLab CI/CD | [DB](database/) · [배포 설정](k3s/) |

## Commit Message 규칙

| **메시지 타입** | **설명**                                                    |
| --------------- | ----------------------------------------------------------- |
| **feat**        | ✨ 새로운 기능 추가 및 기존 기능 수정                       |
| **fix**         | 🐛 버그 수정                                                |
| **docs**        | 📚 문서 및 주석 수정                                        |
| **style**       | 🎨 코드 스타일 및 포맷팅 수정                               |
| **refact**      | ♻️ 기능 변화 없는 코드 리팩터링                             |
| **test**        | ✅ 테스트 코드 추가/수정                                    |
| **chore**       | 🔧 패키지 매니저 수정 및 기타 잡다한 변경(ex: `.gitignore`) |
| **merge**       | 🔀 브랜치 병합                                              |

💡 **사용 예시:**  
feat: 로그인 폼 생성 완료  
fix: 회원가입 에러 수정
