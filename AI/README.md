# 사달라 AI 로컬 실행 가이드

[프로젝트 README](../README.md#ai-구현)

`agent-server`는 LangGraph로 대화 요청을 처리하고, `mcp-server`는 조회와 주문 승인안 생성을 MCP 도구로 제공합니다. 로컬에서는 FastAPI의 `/chat`으로 그래프를 호출할 수 있습니다. 서비스 연동에서는 Kafka 워커가 대화 요청을 소비하고 진행 상태와 결과를 발행합니다.

## 로컬에서 대화 확인하기

Python 3.14 이상, `uv`, GMS 접속 정보가 필요합니다. 각 서버의 `.env.example`을 같은 디렉터리의 `.env`로 복사합니다. MCP는 `MCP_MODE=mock`으로 두고, Agent에는 `GMS_BASE_URL`과 `GMS_API_KEY`를 설정합니다. 기본 MCP 주소는 `http://127.0.0.1:8000/mcp`입니다.

[Agent 환경 변수 예제](agent-server/.env.example) · [MCP 환경 변수 예제](mcp-server/.env.example)

터미널을 두 개 열고 저장소 루트에서 각각 실행합니다.

**MCP 서버**

```sh
cd AI/mcp-server
uv sync
uv run python -m app
```

**Agent 서버**

```sh
cd AI/agent-server
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001
```

아래처럼 시세 조회 요청을 보내면 `reply`, `thread_id`, `approval`이 담긴 JSON을 받습니다. 시세 조회의 `approval`은 `null`입니다. 후속 질문에 응답의 `thread_id`를 전달하면 같은 로컬 대화에서 이어갈 수 있습니다.

```sh
curl http://127.0.0.1:8001/chat \
  -H 'Content-Type: application/json' \
  --data '{"message":"삼성전자 주식 얼마야?"}'
```

Windows에서는 `http://127.0.0.1:8001/docs`의 `/chat`에서 같은 JSON을 입력해 확인할 수 있습니다. 모의 모드의 시세와 계좌 정보는 테스트 데이터를 사용합니다.

[HTTP 엔드포인트](agent-server/app/api/routes.py) · [요청·응답 모델](agent-server/app/schemas.py)

## 단위 테스트

모델과 외부 도구에 테스트 대역을 사용하는 그래프 테스트는 GMS 키 없이 실행할 수 있습니다. 저장소 루트에서 아래 명령을 실행합니다.

```sh
uv run --directory AI/agent-server pytest tests/unit
uv run --directory AI/mcp-server pytest tests/unit
```

[Agent 단위 테스트](agent-server/tests/unit/) · [MCP 단위 테스트](mcp-server/tests/unit/) · [기능별 대화 시나리오](agent-server/tests/scenarios/chat_scenarios.json)

## Kafka 워커 연동

워커는 `AI/agent-server`에서 `uv run python -m app.worker`로 실행합니다. 연동 환경에서 `KAFKA_BOOTSTRAP_SERVERS`, GMS와 MCP 접속 정보를 설정합니다. 기본 요청 토픽은 `ai.chat.request`, 진행 상태와 결과 토픽은 `ai.chat.events`입니다.

[Kafka 계약](contracts/README.md) · [Agent 배포 설정](../k3s/agent-server/README.md) · [MCP 배포 설정](../k3s/mcp-server/README.md)
