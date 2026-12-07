# 스키마 출처 조사 결과

## 검토한 근거 자료

- `BE/database-local/postgresql/01-schema.sql`
- Java JPA 엔티티: `User`, `RefreshToken`, 감사 필드 기본 엔티티
- Java Repository: `UserRepository`, `RefreshTokenRepository`
- `AI/mcp-server/app/auth/crypto.py`와 상호 운용성 테스트 벡터
- `database/docs/kis-credential-encryption-spec-v1.md`

## V3 accounts 명칭 정리

V3은 데이터 재암호화 없이 `accounts`의 물리 DB 컬럼을 명확한 이름으로 rename한다.
`trading_environment`, `account_product_code`, `encryption_key_id`의 값은 AAD의
기존 `environment`, `acnt_prdt_cd`, `key_id` 위치에 그대로 사용한다. 암호문 DB
컬럼은 `encrypted_app_key`, `encrypted_secret_key`,
`encrypted_account_number`가 되지만 AAD field discriminator는 계속 `app_key`,
`secret_key`, `cano_enc`다. V3은 또한 `UNIQUE (user_id)`를 추가해 사용자당
accounts 행을 하나로 제한한다.

두 Python 서비스 모두 SQLAlchemy 모델을 선언하거나 raw SQL을 실행하거나
`Base.metadata.create_all()`을 호출하지 않는다. 현재 MCP는 KIS 인증정보 복호화
계약을 정의하지만, 자체적으로 PostgreSQL 연결을 생성하지는 않는다.

## 불일치 조정 내역

기존 `accounts` 정의에는 `key_iv`가 있지만 `environment`, `acnt_prdt_cd`,
`cano_enc`, `crypto_version`, `key_id`가 없다. 현재 MCP 계약은 각 암호화
BYTEA 필드에 `IV(12) || ciphertext || tag(16)` 형식으로 값을 저장하며, AAD를
재구성하려면 위 메타데이터가 필요하다. 따라서 V1은 현재 계약을 따르며
`key_iv`를 생성하지 않는다.

현재 AAD 구성은 다음과 같다.

```text
kis-credentials|1|{user_id}|{ib_id}|{environment}|{acnt_prdt_cd}|{key_id}|{field}
```

`account_id`는 의도적으로 AAD에 포함하지 않는다. 현재 MCP 문서와 상호 운용성
테스트도 이미 이 규칙을 사용한다. 레포에 포함된 문서에서는 "AAD를 위해
account_id를 사전 할당한다"는 오래된 지침을 찾지 못했다.

V1에는 계약에서 정의한 정확한 암호문 형식 제약조건을 적용했다. `app_key`와
`secret_key`는 29~4124바이트이며, 8바이트 계좌번호를 암호화한 `cano_enc`는
36바이트이다. `crypto_version`의 타입은 `SMALLINT`이고 기본값은 `1`이며,
현재 MCP가 지원하는 유일한 버전인 `1`만 허용한다.

## 범위 관련 참고사항

`chats`와 `messages`는 기존 PostgreSQL 스키마에 있지만, 현재 Java 또는
Python 코드에는 관련 모델, Repository, 쿼리가 없다. 따라서 V1에서는
의도적으로 제외했다. 특히 기존의 `messages.ans_message NOT NULL` 제약조건으로는
비동기 AI 답변이 도착하기 전에 사용자 질문을 먼저 저장하는 흐름을 표현할 수
없다. 채팅 저장 흐름을 구현할 때 최종 설계를 확정하고 새로운 마이그레이션으로
추가해야 한다.

`ibs`는 `accounts`가 참조하는 테이블이므로 유지하지만, V1에서는 증권사 데이터를
초기 데이터로 삽입하지 않는다. `ib_id`는 KIS AAD에 포함되므로 계좌 등록 및 기준
데이터 정책을 통해 변경되지 않는 식별자로 명확히 결정해야 한다. 해당 데이터는
정책 확정 후 별도 마이그레이션으로 추가해야 한다.
