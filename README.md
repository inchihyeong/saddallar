# 사달라 (SADALLAR)

![사달라 — 대화로 조회하고, 확인한 뒤 주문하는 AI 투자 도우미](docs/readme/cover.webp)

![React, Spring Boot, LangGraph, Kafka 기술 배지](docs/readme/tech-badges.webp)

SSAFY 특화 프로젝트 · 국내 주식 시세·계좌 조회와 주문 준비

| 팀 규모 | 내 역할 |
| --- | --- |
| 인원 6명 | 팀장 및 LangGraph 기반 멀티 에이전트 설계 및 구현 |

[프로젝트 소개](#프로젝트-소개) · [주요 기능](#주요-기능) · [내가 맡은 작업](#내가-맡은-작업)\
[기술 스택](#기술-스택) · [로컬 실행](#로컬-실행) · [관련 자료](#관련-자료)

## 프로젝트 소개

국내 주식에 익숙하지 않은 투자자는 종목 시세와 뉴스를 찾고, 계좌 잔고와 보유 종목을 확인하고, 주문 조건을 입력할 때마다 여러 화면을 오가야 합니다. 사달라는 이 과정을 하나의 대화로 이어 줍니다. “삼성전자 주식 얼마야?”처럼 평소 쓰는 말로 물으면 필요한 데이터를 찾아 보여 주고, 매수·매도를 요청하면 주문 승인안을 준비합니다.

![사용 흐름 — 계좌 연결, 채팅 요청, 주문 승인, 상태 확인](docs/readme/service-flow.webp)

Google로 로그인하고 한국투자증권 계좌를 연결합니다. 채팅으로 시세를 묻거나 매수·매도를 요청합니다. 주문하려면 승인안의 종목·수량·가격 조건을 확인하고 최종 승인합니다. 접수와 체결 상태는 **주문·체결 내역**에서 확인합니다.

서버는 채팅 요청을 Kafka로 AI 워커에 전달합니다. LangGraph는 요청에 맞는 도구를 골라 한국투자증권 Open API의 시세·계좌 데이터나 GMS 웹 검색 결과를 가져옵니다. 백엔드는 채팅 진행 이벤트를 SSE로 웹에 전달하고, 승인된 주문을 증권사에 제출합니다. [채팅 이벤트 계약](AI/contracts/README.md) · [주문 실행 계약](docs/order-execution.md)

## 주요 기능

| 사용자가 할 수 있는 일 | 제공하는 정보와 동작 |
| --- | --- |
| **종목·시장 조회** | 종목명으로 시세, 주가 추세와 투자의견을 확인하고 코스피·코스닥 지수와 등락률 상위 종목을 살펴봅니다. |
| **뉴스·금융 용어 검색** | 종목·시장 뉴스를 원문 링크와 함께 읽고, PER·PBR 같은 용어를 대화에서 물어봅니다. |
| **계좌·포트폴리오 확인** | 연결한 계좌의 예수금, 보유 종목, 평가 수익률과 종목별 비중을 확인합니다. |
| **매수·매도 요청과 승인** | 채팅으로 시장가·지정가 주문을 요청하고, 승인 카드에서 수량과 주문 조건을 확인해 제출합니다. |
| **주문·체결 내역 조회** | 기간별 주문 내역에서 접수 여부, 체결 수량·가격과 남은 수량을 확인합니다. |

### 대표 화면

![사달라 랜딩 화면의 서비스 소개와 지금 시작하기 버튼](docs/readme/landing.webp)

*로컬 실행 화면 · 서비스 소개와 Google 로그인으로 이어지는 시작 버튼을 볼 수 있습니다.*

![삼성전자 시장가 매수 예시의 수량과 예상 금액이 표시된 주문 미리보기](docs/readme/order-preview.webp)

*로컬 실행 화면 · 랜딩의 주문 미리보기에서 예시 수량과 예상 금액을 확인할 수 있습니다.*

## 내가 맡은 작업

<a name="ai-구현"></a>

LangGraph 기반 멀티 에이전트의 설계와 구현을 맡았습니다. 채팅 요청을 기능별로 분류하고, 종목·계좌·뉴스 데이터를 조회해 답변을 만들며, 자연어 주문 요청을 승인 카드에 쓰이는 구조화된 데이터로 변환하는 그래프를 구현했습니다.

### LangGraph 설계

라우터는 현재 질문과 최근 대화를 읽고 Pydantic으로 구조화한 의도를 `StateGraph`의 조건부 분기에 전달합니다. “삼성전자 살까 고민 중인데 지금 얼마야?”는 시세 조회로 분기합니다. 아래 다이어그램은 실제 그래프에서 같은 처리 방식을 쓰는 경로를 묶어 보여 줍니다. [의도 라우터](AI/agent-server/app/graph/nodes/router.py) · [그래프 구성](AI/agent-server/app/graph/builder.py)

```mermaid
flowchart TD
    request["현재 질문과 최근 대화"] --> router{"의도 분류"}
    router -->|주문| order{"주문 조건 검증"}
    order -->|조건이 갖춰진 승인안 요청| draft["종목 식별·승인안 준비"]
    order -->|주문 조회| react["ReAct 에이전트"]
    router -->|시장 동향| react
    react -->|추가 조회| tools["MCP 도구 호출"]
    tools -->|도구 결과| react
    router -->|종목·계좌·뉴스| lookup["기능별 조회·결과 검증"]
    router -->|개념·서비스·범위 밖| guidance["개념 설명 또는 안내"]
    order -->|조건 누락 안내| final["최종 응답 가드레일"]
    draft --> final
    react -->|답변 또는 반복 한도| final
    lookup --> final
    guidance --> final
    final --> response(["응답 반환"])
```

종목·계좌·뉴스는 기능별로 조회와 검증 순서를 정했습니다. 시장 동향과 주문 조회는 도구 결과에 따라 다음 호출을 고를 수 있게 ReAct 루프를 쓰고 반복 횟수에 상한을 뒀습니다. 조회 결과와 승인안은 `GraphState`로 노드 간에 전달하고, 사용자 ID·거래 환경·추적 ID는 실행 단위의 `RequestContext`에 담습니다. Kafka 워커는 백엔드의 메시지 스냅샷에서 대화 상태를 복원합니다. [상태 모델](AI/agent-server/app/graph/state.py) · [대화 복원](AI/agent-server/app/services/orchestrator.py)

### 주문 조건 검증과 승인안 생성

“삼성전자 사줘”에는 수량과 주문 유형이 빠져 있습니다. 필요한 조건을 다시 묻고, 종목 검색 결과가 모호하면 후보를 제시하도록 했습니다.

```mermaid
flowchart TD
    request(["주문 승인안 요청"]) --> conditions{"필수 조건을 충족했는가?"}
    conditions -->|누락| ask["누락된 조건을 다시 질문"]
    conditions -->|충족| identify["종목명 검색 또는 입력 코드 사용"]
    identify --> stock{"종목이 확정됐는가?"}
    stock -->|미확정| choose["후보 선택·종목 재입력 안내"]
    stock -->|확정| draft["MCP 승인안 생성"]
    draft -->|성공| approval["확인 문구와 승인안 반환"]
    draft -->|실패| failure["실패 사유 안내"]
```

종목은 이름을 검색하거나 사용자가 입력한 종목코드로 식별합니다. `create_order_draft` 도구는 주문 가능 조건을 확인하고, 그래프는 승인 카드에 필요한 수량·예상 금액·만료 시각을 `approval`에 담아 반환합니다. 사용자가 카드를 최종 승인하면 Spring Boot 백엔드가 주문을 제출합니다. [조건 검증](AI/agent-server/app/graph/nodes/order_guardrail.py) · [종목 식별](AI/agent-server/app/graph/nodes/order_identification.py) · [승인안 생성](AI/agent-server/app/graph/nodes/order_draft.py) · [주문 그래프 테스트](AI/agent-server/tests/unit/test_order_graph.py)

### 조회 결과 검증과 답변 생성

시세만 묻는 요청은 검증된 가격으로 바로 응답하고, 추세나 투자의견을 요청했을 때 상세 조회를 수행하도록 분기했습니다. 포트폴리오는 잔고·보유 종목·비중 분석에 맞는 도구를 선택합니다. 뉴스는 요청 기간과 기사 URL을 확인하고 중복을 제거한 뒤, 출처가 포함된 요약을 생성합니다. [종목 데이터 검증](AI/agent-server/app/graph/nodes/stock_guardrail.py) · [포트폴리오 도구](AI/agent-server/app/graph/nodes/portfolio_tools.py) · [뉴스 필터](AI/agent-server/app/graph/nodes/news_filter.py)

## 기술 스택

| 영역 | 기술 | 코드·설정 |
| --- | --- | --- |
| 프런트엔드 | React, TypeScript, Vite, React Router, Zustand, Recharts | [패키지 설정](FE/package.json) |
| 백엔드 | Java 17, Spring Boot, Spring Data JPA, Spring Security, SSE | [Gradle 설정](BE/build.gradle) |
| AI·외부 서비스 | Python 3.14+, LangGraph, LangChain, FastAPI, MCP, SSAFY GMS, 한국투자증권 Open API | [Agent](AI/agent-server/) · [MCP 서버](AI/mcp-server/) |
| 데이터·메시징 | PostgreSQL, Flyway, Redis, Kafka | [마이그레이션](database/) · [이벤트 계약](AI/contracts/) |
| 배포 | Docker, k3s, Kustomize, GitLab CI/CD, Vercel | [클러스터 설정](k3s/) · [Vercel 설정](FE/vercel.json) |

## 로컬 실행

### AI 대화 실행

Python 3.14 이상과 `uv`가 필요합니다. Agent와 MCP 서버의 `.env.example`을 각각 같은 폴더의 `.env`로 복사합니다. Agent에는 `GMS_BASE_URL`, `GMS_API_KEY`, `MCP_SERVER_URL=http://127.0.0.1:8000/mcp`를 설정합니다. MCP는 `MCP_MODE=mock`, `TRADING_ENABLED=false`로 두면 시세와 계좌 조회에 예제 데이터를 사용합니다. [Agent 환경 변수 예제](AI/agent-server/.env.example) · [MCP 환경 변수 예제](AI/mcp-server/.env.example)

저장소 루트에서 터미널을 두 개 열어 각각 실행합니다.

```sh
# 터미널 1 · MCP 서버
cd AI/mcp-server
uv sync --locked
uv run python -m app
```

```sh
# 터미널 2 · Agent 서버
cd AI/agent-server
uv sync --locked
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001
```

[로컬 API 문서](http://127.0.0.1:8001/docs)에서 `POST /chat`에 `{"message":"삼성전자 주식 얼마야?"}`를 보내면 응답을 확인할 수 있습니다. 단위 테스트와 Kafka 워커 실행 명령은 [AI 로컬 실행 가이드](AI/README.md)에 있습니다.

### 웹 화면과 백엔드

Node.js 22 LTS를 사용합니다. `FE/.env.example`을 `FE/.env.local`로 복사한 뒤 아래 값을 설정합니다. 랜딩과 주문 미리보기는 프런트엔드만 띄워 확인할 수 있습니다. [프런트엔드 환경 변수 예제](FE/.env.example)

```dotenv
VITE_BASE_URL=/api
VITE_DEV_BASE_URL=http://localhost:8080
VITE_GOOGLE_CLIENT_ID=<GOOGLE_CLIENT_ID>
```

```sh
cd FE
npm ci
npm run dev
```

웹 개발 서버는 기본적으로 [localhost:5173](http://localhost:5173)에서 열리고, `/api` 요청을 백엔드로 전달합니다. `npm run build`로 배포용 번들을 생성합니다.

백엔드 연동에는 JDK 17과 Docker가 필요합니다. 저장소 루트에서 아래 명령으로 로컬 PostgreSQL을 시작한 뒤, [Flyway 가이드](database/README.md#local-use)에 따라 스키마를 적용합니다. Redis와 Kafka는 `local` 프로필에 정의된 접속 주소를 사용합니다. [백엔드 로컬 설정](BE/src/main/resources/application-local.yaml)

```sh
docker compose -f BE/database-local/docker-compose.yaml up -d
```

백엔드 실행 전에 아래 환경 변수를 설정합니다. 로그인에는 Google OAuth 콘솔에도 같은 콜백 URI를 등록해야 합니다.

| 환경 변수 | 설정값 또는 용도 |
| --- | --- |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Google OAuth 자격 증명. Client ID는 프런트엔드와 동일 |
| `GOOGLE_REDIRECT_URI` | `http://localhost:5173/auth/google/callback` |
| `JWT_SECRET` | 32바이트 이상의 로그인 토큰 서명 키 |
| `APPKEY_ENC_CURRENT_KEY_ID`, `APPKEY_ENC_KEY_V1` | 키 버전 `v1`과 Base64로 인코딩한 32바이트 계좌 자격 증명 암호화 키 |
| `KIS_URL` | 증권사 API 기본 주소. 실연동에는 발급받은 계좌 자격 증명 필요 |
| `AI_OUTBOX_RELAY_ENABLED`, `AI_CHAT_EVENTS_CONSUMER_ENABLED`, `AI_NOTIFICATIONS_ENABLED` | 웹의 AI 대화까지 연결할 때 Kafka 워커를 실행하고 세 값을 `true`로 설정 |

```sh
cd BE
./gradlew bootRun --args='--spring.profiles.active=local'
```

Windows PowerShell에서는 `.\gradlew.bat bootRun --args='--spring.profiles.active=local'`을 사용합니다. [외부 서비스 설정](exec/02_외부_서비스_정보.md) · [Kafka 워커 연동](AI/README.md#kafka-워커-연동)

## 관련 자료

| 자료 | 내용 |
| --- | --- |
| [제출용 산출물](exec/README.md) | 제출 당시 서비스·API 주소와 산출물 목록 |
| [시연 시나리오](exec/04_시연_시나리오.md) | 랜딩부터 주문·체결 내역까지 화면별 시연 순서 |
| [포팅 매뉴얼](exec/01_포팅_매뉴얼.md) | 빌드, 환경 변수, 외부 서비스와 배포 절차 |
| [기능별 AI 대화 예제](AI/agent-server/tests/scenarios/chat_scenarios.json) | 종목 조회와 여러 번에 걸쳐 주문 조건을 입력하는 예시 |
| [배포·운영 문서](docs/runtime-deploy-operation.md) | 런타임 설정과 배포 절차 |

<details>
<summary>커밋 메시지 규칙</summary>

형식은 `타입: 변경 내용`입니다. 예를 들어 `feat: 로그인 폼 생성 완료`로 작성합니다.

| 타입 | 용도 |
| --- | --- |
| `feat`, `fix` | 기능 추가·수정, 버그 수정 |
| `docs`, `style` | 문서·주석 수정, 코드 포맷팅 |
| `refact`, `test` | 동작을 유지하는 리팩터링, 테스트 추가·수정 |
| `chore`, `merge` | 설정·의존성 변경, 브랜치 병합 |

</details>
