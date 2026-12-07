# Application Logging & Tracing Design

## 1. 목적

본 문서는 Spring Boot 애플리케이션에서 사용할 로깅 및 추적 체계의 기준을 정의한다.

인프라 계층의 로그 수집 및 저장은 별도로 구성하며, 애플리케이션은 다음 범위까지만 책임진다.

- 어떤 이벤트를 로그로 남길지 결정
- 로그 레벨 정의
- 공통 로그 필드 정의
- 요청 및 외부 API 호출 추적
- 비동기 처리 추적을 위한 식별자 설계
- 개인정보 및 인증정보 로그 유출 방지
- stdout/stderr를 통한 로그 출력

최종 로그 수집 구조는 다음과 같다.

```text
Spring Application
        │
        │ stdout / stderr
        ▼
Kubernetes Container Log
        │
        ▼
Infrastructure Log Collector
        │
        ▼
Loki
        │
        ▼
Grafana
```

애플리케이션은 Loki 또는 Grafana와 직접 통신하지 않는다.

---

# 2. 전체 관측성 구조

향후 시스템의 관측성은 크게 세 영역으로 구성한다.

```text
Observability
│
├── Logging
│   ├── TRACE
│   ├── DEBUG
│   ├── INFO
│   ├── WARN
│   └── ERROR
│
├── Tracing
│   ├── traceId
│   ├── spanId
│   └── correlationId
│
└── Metrics
    ├── Request latency
    ├── Error rate
    ├── External API latency
    ├── Kafka consumer lag
    └── 기타 시스템 지표
```

현재 구현 범위는 **Logging + 기본 Tracing**이다.

Metrics와 실제 분산 트레이싱 백엔드 구성은 이후 단계에서 확장한다.

---

# 3. 로그 레벨 정책

## TRACE

가장 상세한 실행 흐름을 확인하기 위한 로그이다.

평상시 활성화하지 않으며 특정 패키지나 기능을 디버깅할 때 제한적으로 사용한다.

사용 예:

- 복잡한 처리 단계 확인
- 외부 API Adapter 내부 세부 처리
- 메시지 변환 과정
- 특정 장애 재현

```text
TRACE = 장애 분석 또는 세부 디버깅용
```

운영환경에서는 기본적으로 비활성화한다.

---

## DEBUG

개발자가 내부 로직 및 분기를 추적하기 위한 로그이다.

사용 예:

- 서비스 내부 처리 시작
- 조건 분기 결과
- 조회 결과 존재 여부
- 외부 API 요청 시작
- 내부 상태 변경 과정

예:

```text
event=broker_validation_started
brokerCode=KIS
```

운영환경에서는 기본적으로 비활성화한다.

---

## INFO

정상적인 시스템 동작 중 **운영상 의미가 있는 이벤트**를 기록한다.

단순한 메서드 진입/종료는 INFO로 남기지 않는다.

사용 예:

- 로그인 성공
- 로그아웃 성공
- 증권계좌 연동 성공
- 증권계좌 연동 해제
- 주문 생성
- 주문 체결
- 외부 API 호출 성공
- HTTP 요청 처리 완료

예:

```text
event=broker_account_linked
userId=17
brokerCode=KIS
accountId=31
```

---

## WARN

시스템이 정상적으로 대응할 수 있지만 운영상 확인할 가치가 있는 비정상 상황이다.

사용 예:

- 외부 API Rate Limit
- 잘못된 증권사 Credential
- 예상보다 긴 외부 API 응답
- 만료된 인증정보
- 중복된 요청
- 재시도 발생
- 외부 시스템의 4xx 오류

예:

```text
event=broker_validation_failed
brokerCode=KIS
reason=INVALID_CREDENTIALS
```

BusinessException이라는 이유만으로 무조건 WARN으로 기록하지 않는다.

로그 레벨은 예외 클래스보다 **운영상 중요도**를 기준으로 결정한다.

---

## ERROR

정상적인 비즈니스 흐름으로 처리하기 어렵거나 개발자 확인이 필요한 시스템 실패이다.

사용 예:

- 예상하지 못한 Exception
- DB 연결 실패
- 외부 API 통신 자체 불가능
- Serialization / Deserialization 실패
- 내부 상태 불일치
- 처리 불가능한 시스템 오류

예:

```text
event=unexpected_exception
errorCode=INTERNAL_ERROR
```

예상하지 못한 Exception은 반드시 Stack Trace를 함께 기록한다.

---

# 4. 환경별 로그 정책

환경과 로그 레벨은 서로 다른 개념으로 관리한다.

```text
Environment
├── local
├── dev
└── prod
```

권장 기본값은 다음과 같다.

| 환경 | Application | Framework |
|---|---|---|
| local | DEBUG | INFO |
| dev | DEBUG 또는 INFO | INFO |
| prod | INFO | INFO |

TRACE는 환경 전체에 활성화하지 않고 필요 시 특정 패키지에만 임시 적용한다.

예:

```yaml
logging:
  level:
    root: INFO
    com.fourdollars: DEBUG
```

특정 KIS 연동 문제 분석 시:

```yaml
logging:
  level:
    com.fourdollars.broker.kis: TRACE
```

---

# 5. 로그 유형

애플리케이션 로그는 목적에 따라 다음 네 종류로 구분한다.

## 5.1 HTTP Request Log

HTTP 요청의 최종 결과를 기록한다.

주요 필드:

```text
method
uri
status
elapsedMs
traceId
userId
```

예:

```text
event=http_request_completed
method=POST
uri=/api/v1/accounts
status=200
elapsedMs=243
```

모든 Controller에서 직접 로그를 찍지 않고 공통 필터 또는 인터셉터에서 처리한다.

Health Check 등 반복적으로 발생하는 운영 요청은 필요에 따라 제외한다.

예:

```text
/actuator/health
```

---

# 5.2 Business Event Log

비즈니스적으로 의미 있는 상태 변화를 기록한다.

예:

```text
broker_account_linked
broker_account_disconnected
order_created
order_completed
login_succeeded
logout_succeeded
```

Business Event는 INFO를 기본으로 한다.

---

# 5.3 Integration Log

외부 시스템과의 통신 상태를 기록한다.

현재 주요 대상:

```text
한국투자증권 API
AI Agent
MCP Server
Kafka
기타 외부 API
```

주요 필드:

```text
target
operation
result
elapsedMs
errorCode
```

증권 API 예:

```text
event=external_api_completed
target=KIS
operation=TOKEN_ISSUE
result=success
elapsedMs=184
```

실패 예:

```text
event=external_api_failed
target=KIS
operation=TOKEN_ISSUE
reason=RATE_LIMITED
```

---

# 5.4 Exception Log

애플리케이션에서 최종적으로 처리되는 예외를 기록한다.

예외는 여러 계층에서 반복해서 기록하지 않는다.

```text
Controller
    ↓
Service
    ↓
Repository
    ↓
Exception 발생
```

각 계층에서 모두 ERROR 로그를 남기면 동일 장애가 여러 번 기록된다.

따라서 원칙은 다음과 같다.

> Exception은 해당 예외를 최종적으로 처리하거나 의미를 변환하는 지점에서 기록한다.

예상하지 못한 Exception은 `GlobalExceptionHandler`에서 ERROR + Stack Trace로 기록한다.

---

# 6. Tracing 정책

## traceId

하나의 기술적인 요청 흐름을 식별한다.

예:

```text
Client
  ↓
Backend
  ↓
KIS API
```

전체 흐름을 동일 traceId로 추적할 수 있어야 한다.

```text
traceId=a82f...
```

HTTP Request 단위 추적에는 별도의 requestId를 우선 도입하지 않고 traceId를 사용한다.

---

## spanId

하나의 trace 내부 개별 작업을 식별한다.

예:

```text
traceId=A

HTTP Request       spanId=01
Account Service    spanId=02
KIS API Call       spanId=03
```

직접 생성하기보다는 Tracing Library에서 관리하도록 한다.

---

## correlationId

HTTP 요청보다 생명주기가 긴 **비동기 업무 단위**를 식별한다.

예:

```text
Client Request
      │
      ▼
Backend
      │
      ├── HTTP 종료
      │
      ▼
Kafka
      │
      ▼
Agent
      │
      ▼
MCP
      │
      ▼
Broker
```

이 경우 각각의 기술적 trace가 달라질 수 있다.

따라서 전체 비즈니스 작업은:

```text
correlationId=ORDER-7821
```

등으로 추적한다.

정리하면:

```text
traceId
→ 기술적인 호출 흐름

spanId
→ 해당 흐름 내부의 개별 작업

correlationId
→ 여러 비동기 실행을 연결하는 비즈니스 작업
```

correlationId는 Kafka/비동기 로직 구현 시 본격적으로 적용한다.

---

# 7. 공통 로그 필드

가능한 범위에서 다음 필드 이름을 통일한다.

```text
event
traceId
spanId
correlationId
userId
method
uri
status
elapsedMs
errorCode
```

도메인별 필드는 필요한 경우 추가한다.

증권 도메인 예:

```text
brokerCode
accountId
operation
result
```

주문 도메인 예:

```text
orderId
stockCode
orderType
```

---

# 8. Event Naming Convention

로그 메시지를 자유로운 자연어 위주로 작성하지 않는다.

Bad:

```text
계좌 연동 성공했습니다.
KIS 요청 시작합니다.
API 처리 완료!
```

Good:

```text
event=broker_account_linked
event=broker_validation_started
event=external_api_completed
event=http_request_completed
```

Event 이름은 다음 규칙을 권장한다.

```text
snake_case
```

형태:

```text
대상_행위_결과
```

예:

```text
broker_account_linked
broker_validation_failed
external_api_completed
http_request_completed
order_created
```

---

# 9. 민감정보 로깅 정책

증권 서비스를 다루므로 로그 보안 정책을 강하게 적용한다.

## 로그 가능

```text
userId
accountId
brokerCode
traceId
spanId
correlationId
errorCode
HTTP status
elapsedMs
```

## 필요한 경우 마스킹 후 사용

```text
accountNumber
email
```

예:

```text
12345678901
↓
*******8901
```

## 로그 절대 금지

```text
Password

JWT
Access Token
Refresh Token
Authorization Header
Cookie

KIS AppKey
KIS AppSecret

계좌번호 전체

Credential DTO 전체

HTTP Request Body 전체
HTTP Response Body 전체
```

특히 다음 패턴은 금지한다.

```java
log.debug("request={}", request);
```

Credential이 포함된 Java record/DTO는 자동 생성된 `toString()`을 통해 민감정보가 출력될 가능성이 있기 때문이다.

대신 필요한 필드만 명시한다.

```java
log.debug(
    "event=broker_validation_started brokerCode={} userId={}",
    brokerCode,
    userId
);
```

---

# 10. SQL Logging 정책

SQL Logging은 상시 활성화하지 않는다.

특히 다음과 같은 Hibernate Parameter Binding Log는 사용하지 않는다.

```text
org.hibernate.orm.jdbc.bind: TRACE
```

해당 로그는 실제 SQL Parameter 값을 출력할 수 있기 때문에 향후 계좌번호 및 Credential 관련 데이터가 노출될 수 있다.

`show-sql: true` 역시 SQL을 Console에 직접 출력하므로 공용 개발환경 및 운영환경에서는 비활성화를 원칙으로 한다.

필요한 경우 Local 환경에서만 일시적으로 활성화한다.

권장:

```yaml
spring:
  jpa:
    show-sql: false
```

---

# 11. Structured Logging

환경별 출력 방식은 다음 방향을 목표로 한다.

## Local

개발자가 읽기 편한 Console Log를 사용한다.

```text
2026-09-10 13:41:23 INFO ...
```

## Dev / Production

Machine Parsing이 가능한 Structured Log를 사용한다.

예:

```json
{
  "@timestamp": "2026-09-10T13:41:23.102+09:00",
  "level": "INFO",
  "message": "Broker account linked",
  "event": "broker_account_linked",
  "traceId": "7e431...",
  "spanId": "abc21...",
  "userId": 17,
  "brokerCode": "KIS",
  "accountId": 31
}
```

애플리케이션은 이를 stdout/stderr로 출력한다.

로그의 수집, 전달, 저장, 검색은 인프라 계층에서 담당한다.

---

# 12. 계좌 연동 API 적용 예시

향후 증권계좌 연결 요청의 로그 흐름은 다음과 같다.

```text
POST /api/v1/accounts
        │
        │ traceId=A82F
        ▼
HTTP Request
        │
        ▼
AccountService
        │
        ├─ DEBUG
        │  event=broker_validation_started
        │
        ▼
KisValidator
        │
        ├─ External API Call
        │
        ├─ INFO
        │  event=external_api_completed
        │  target=KIS
        │  operation=VALIDATE_ACCOUNT
        │  elapsedMs=183
        │
        ▼
Account Save
        │
        ├─ INFO
        │  event=broker_account_linked
        │
        ▼
HTTP Response
        │
        └─ INFO
           event=http_request_completed
           status=200
           elapsedMs=226
```

실패하는 경우:

```text
DEBUG
event=broker_validation_started

WARN
event=broker_validation_failed
brokerCode=KIS
reason=INVALID_CREDENTIALS

INFO
event=http_request_completed
status=400
```

예상하지 못한 시스템 오류의 경우:

```text
ERROR
event=unexpected_exception
traceId=A82F
stackTrace=...
```

---

# 13. 초기 구현 범위

1차 구현에서는 다음 범위까지만 구축한다.

```text
1. 로그 레벨 및 정책 정의
2. Local / Dev / Prod 로그 설정 분리
3. Structured Logging
4. Micrometer 기반 traceId / spanId 적용
5. HTTP Request Logging
6. GlobalExceptionHandler Logging
7. 외부 API Integration Logging
8. 민감정보 로그 방지
```

다음 항목은 이후 단계에서 구현한다.

```text
Kafka trace propagation
correlationId 기반 비동기 업무 추적
Distributed Tracing Backend
Metrics Dashboard
Alerting
```

---

# 14. 핵심 원칙

애플리케이션 로그는 다음 다섯 가지 원칙을 따른다.

1. **로그는 많게 남기는 것이 아니라 추적 가능하게 남긴다.**
2. **INFO는 운영적으로 의미 있는 이벤트만 기록한다.**
3. **하나의 요청은 traceId를 통해 연결 가능해야 한다.**
4. **비동기 업무는 correlationId로 확장한다.**
5. **인증정보와 금융 관련 민감정보는 어떤 로그 레벨에서도 출력하지 않는다.**