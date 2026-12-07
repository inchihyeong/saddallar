# KIS 인증정보 암복호화 명세 v1

- 작성일: 2026-09-07
- 대상: Java BE / Python MCP / PostgreSQL
- 상태: **MCP(Python) 복호화 구현·검증 완료 (2026-09-08).** 로컬 PostgreSQL 스키마 반영 완료. **Java 구현 대기**
- 변경: 2026-09-08 AAD 에서 `account_id` 제외 (§5.1). 이전 벡터·Java 검증 결과는 무효
- 기준 자료: 첨부 `01-schema(1).sql`의 `accounts` 정의 및 본 문서 하단 공식 자료

> 핵심: 앱키·시크릿·계좌번호를 각각 AES-256-GCM으로 암호화한다. 매번 새 IV를 생성하고 `IV(12) || CT || Tag(16)` 원시 바이트를 저장한다. 키 버전과 AAD 규칙을 Java·Python에서 동일하게 구현한다.
>
> **이전 초안과의 차이:** 본 명세는 실제 사용자 계좌 보호를 기준으로 **AAD 사용**, **계좌번호 암호화**를 채택한다. 이전의 `AAD 미사용`·`cano VARCHAR(8)` 초안과 호환되지 않는다. 두 방식을 혼용하거나 인증 실패 후 AAD 없이 재시도하지 않는다.

## 1. 범위와 역할

| 구성요소 | 책임 |
|---|---|
| Java BE | 사용자 인증·계좌 소유권 확인, 온보딩 입력 검증, 암호화, DB 저장, 키 회전 |
| PostgreSQL | 암호문과 복호화에 필요한 비밀 아닌 메타데이터 저장 |
| Python MCP 서버 | 인증된 사용자 소유 계좌 조회, 복호화, KIS 요청, 민감정보 제거 후 결과 반환 |
| 배포 담당 | 환경별 암호화 키 배포, 이전 키 보존·폐기, 접근 권한 및 로그 관리 |

- MCP는 운영상 복호화만 수행한다. 단, AES는 대칭키 방식이므로 같은 키를 가진 프로세스를 암호학적으로 ‘복호화만 가능’하게 제한하는 것은 아니다.
- 인증정보 평문과 AES 키를 LLM 프롬프트, tool 응답, 프런트 응답에 전달하지 않는다.
- 인증정보 등록은 전용 HTTPS 입력 경로를 사용한다. 채팅창에 키를 입력받지 않는다.
- 본 명세의 계좌 필드는 KIS의 계좌번호 체계(8-2)에 한정한다. 다른 증권사까지 지원할 때는 증권사별 명세를 별도로 정의한다.
- KIS 계좌번호를 앱키에서 추출하거나 계좌 목록 API로 자동 확보할 수 있다고 가정하지 않는다. 온보딩에서 사용자에게 입력받는다.

## 2. 확정 파라미터

| 항목 | 값 |
|---|---|
| 알고리즘 | AES-256-GCM |
| Java transformation | `AES/GCM/NoPadding` |
| Python API | `cryptography.hazmat.primitives.ciphers.aead.AESGCM` |
| AES 키 | 보안 난수로 생성한 정확히 32바이트 |
| IV / Nonce | 정확히 12바이트, 매 암호화 호출마다 새로 생성 |
| 인증 태그 | 정확히 16바이트 = 128비트 |
| 평문 인코딩 | UTF-8, BOM 없음 |
| AAD | 사용 필수. 5절의 문자열을 UTF-8로 인코딩 |
| 저장 형식 | `IV || Ciphertext || Tag`, 구분자·길이 헤더 없음 |
| DB 타입 | `BYTEA`, Base64 인코딩하지 않음 |
| Base64 | 필요한 JSON·환경변수·테스트 표현에만 사용. 표준 알파벳, 패딩 유지, 줄바꿈 없음 |
| 암호화 형식 버전 | DB `encryption_format_version = 1` |
| 키 버전 | DB `encryption_key_id = v1`, `v2`, … |

`||`는 SQL 연산을 실행하라는 뜻이 아니라 바이트 배열을 순서대로 이어 붙인다는 표기다. 암호화 형식 버전과 AES 키 버전은 서로 다르다. 키만 교체하면 `encryption_format_version`은 바뀌지 않는다.

프로젝트 입력 한도는 앱키·시크릿 각각 UTF-8 기준 1~4096바이트로 정한다. 이는 KIS 공식 길이 주장이 아니라 비정상 대용량 입력을 막기 위한 서비스 한도다. 원본 앱키·시크릿을 자동으로 trim, 대소문자 변환, 유니코드 정규화하지 않는다. 복호화 시에도 strict UTF-8 디코딩을 사용한다.

## 3. 암호문 저장 규칙

| DB 컬럼 | AAD field | 평문 | 저장값 |
|---|---|---|---|
| `encrypted_app_key` | `app_key` | KIS 앱키 문자열 | 개별 IV + 암호문 + 태그 |
| `encrypted_secret_key` | `secret_key` | KIS 시크릿 문자열 | 개별 IV + 암호문 + 태그 |
| `encrypted_account_number` | `cano_enc` | 계좌번호 앞 8자리 문자열 | 개별 IV + 암호문 + 태그 |

- 세 컬럼을 각각 독립적으로 암호화한다. 한 행을 처음 저장할 때 AES-GCM 암호화는 총 3회다.
- 같은 AES 키를 사용하는 모든 사용자·컬럼·갱신·서버 인스턴스에서 키/IV 조합이 재사용되지 않아야 한다.
- Java 운영 IV는 `SecureRandom.nextBytes(new byte[12])`에 해당하는 방식으로 생성한다. Python 테스트 도구의 비결정적 암호화는 `secrets.token_bytes(12)`를 사용한다.
- 시각, 계좌 ID, 사용자 ID, UUID 잘라내기, 일반 의사난수, 고정값으로 IV를 만들지 않는다.
- 운영 암호화 API는 외부 입력으로 IV를 받지 않는다. 고정 IV 주입은 격리된 테스트 전용 함수에서만 허용한다.
- 보안 난수도 수학적으로 충돌 가능성이 0은 아니다. 동일한 원본 키를 여러 `key_id`로 재사용하지 않고, 키 사용량을 관리한다. 프로젝트 운영 정책으로 한 원본 키의 전체 암호화 호출 수를 **100만 회 이하**로 제한하고 그 전에 교체한다. 세 필드 암호화는 3회로 센다. 이는 프로젝트의 보수적 한도이며 NIST의 고정 의무값을 의미하지 않는다.
- `key_iv` 삭제나 바이트 결합만으로 IV 재사용이 방지되지는 않는다. 생성 로직과 키 운영 정책이 핵심이다.

파싱은 0부터 시작하는 바이트 인덱스를 기준으로 한다.

```text
iv                 = stored[0:12]
ciphertext_and_tag = stored[12:]
ciphertext         = stored[12:-16]  # 설명용. AESGCM에는 태그를 포함해 전달한다.
tag                = stored[-16:]
```

암호문 전체 길이는 `평문 UTF-8 바이트 수 + 28`이다. DB `encrypted_app_key`와
`encrypted_secret_key`는 29~4124바이트, `encrypted_account_number`는 정확히
36바이트다. AAD field 이름은 계속 `app_key`, `secret_key`, `cano_enc`를 사용한다.
이 길이 검사는 인증 태그 검증을 대체하지 않는다.

## 4. 키 관리

### 4.1 설정 이름과 매핑

```dotenv
# Java 암호화 시 선택할 키. 실제 값은 배포 환경에서 주입한다.
APPKEY_ENC_CURRENT_KEY_ID=v1

# 아래 값은 설명용 자리표시자다. 그대로 실행하거나 Git에 실키를 쓰지 않는다.
APPKEY_ENC_KEY_V1=<Base64로 인코딩한 32바이트 보안 난수>
```

| 동작 | 선택 기준 |
|---|---|
| Java 신규 암호화 | `APPKEY_ENC_CURRENT_KEY_ID` |
| Java/Python 복호화 | 해당 DB 행의 `key_id` |
| `v1` 해석 | `APPKEY_ENC_KEY_V1` |
| `v12` 해석 | `APPKEY_ENC_KEY_V12` |

1. `key_id`는 정규식 `^v[1-9][0-9]{0,30}$`를 만족해야 한다. 최대 32자이며 `V1`, `v01`, 공백을 허용하지 않는다.
2. 형식 검증 후 `APPKEY_ENC_KEY_` + ASCII 대문자 변환한 `key_id`로 이름을 만든다. Java는 필요 시 `Locale.ROOT`를 명시한다.
3. 실제 조회는 서버 시작 시 검증·로딩한 키 맵에서 한다. DB 값으로 임의 경로·외부 URL·Secret을 탐색하지 않는다.
4. Base64를 엄격하게 디코딩하고 길이 32바이트를 검사한다. 디코딩한 값을 표준 Base64로 다시 인코딩한 결과가 설정 문자열과 동일해야 한다. 이 규칙으로 패딩 생략·줄바꿈·비표준 표현을 거부한다.
5. Base64 문자열 자체의 UTF-8 바이트, Hex 문자열, 비밀번호 해시를 AES 키로 사용하지 않는다. 별도 KDF도 사용하지 않는다.
6. 알 수 없는 `key_id`이면 즉시 실패한다. 현재 키나 다른 키를 차례대로 시도하지 않는다.

### 4.2 시작 및 배포 검증

- 신규 암호화를 하는 Java는 현재 키 ID와 해당 키가 반드시 있어야 한다.
- 복호화만 하는 MCP는 현재 키 선택 설정이 필수는 아니지만 DB의 서비스 대상 행을 읽는 데 필요한 모든 키 버전이 있어야 한다.
- 설정된 키의 형식·길이가 잘못되면 서버를 정상 준비 상태로 올리지 않는다. 운영 전 대상 DB의 `key_id` 목록과 키 맵도 점검한다.
- 같은 환경의 Java·MCP에 같은 원본 키를 안전하게 주입한다. 개발·테스트·운영의 키를 분리한다.
- 실제 키는 Git, Docker 이미지, 명세, 일반 설정 파일, 로그에 넣지 않는다. 배포 Secret 관리 수단을 사용하고 허가된 런타임에만 주입한다.
- 로컬 `.env`는 Git 제외 및 파일 권한 제한을 적용한다. `.env` 파일을 만드는 것만으로 Java에 자동 로딩된다고 가정하지 않는다.
- `application.yml`에는 환경변수 참조만 두고 실제 키 값을 적지 않는다. 진단 엔드포인트의 환경변수·설정 노출도 차단한다.

## 5. AAD 규칙

### 5.1 목적과 고정 형식

AAD는 암호화하지 않지만 인증 태그에 연결되는 데이터다. 암호문이 원래 계좌·사용자·컬럼과 다른 위치에서 사용되는 것을 감지하도록 다음 형식으로 고정한다.

```text
kis-credentials|1|{user_id}|{ib_id}|{environment}|{acnt_prdt_cd}|{key_id}|{field}
```

DB 컬럼은 AAD 표현과 의도적으로 다르다. `trading_environment` 값은 `environment`
위치에, `account_product_code` 값은 `acnt_prdt_cd` 위치에,
`encryption_key_id` 값은 `key_id` 위치에 넣는다. 암호문 DB 컬럼은 각각
`encrypted_app_key` → `app_key`, `encrypted_secret_key` → `secret_key`,
`encrypted_account_number` → `cano_enc`으로 대응한다. 이 AAD 문자열과 field
discriminator는 DB rename으로 변경하지 않는다.

| 요소 | 규칙 |
|---|---|
| 접두어 | 정확히 `kis-credentials` |
| 버전 | 현재는 정확히 `1` |
| `user_id`, `ib_id` | 서버가 확인한 양의 정수, 부호·쉼표·선행 0 없는 ASCII 십진수 |
| `environment` | 정확히 `real` 또는 `demo` |
| `acnt_prdt_cd` | 정확히 ASCII 숫자 2자리. 선행 0 유지 |
| `key_id` | 4절의 검증된 키 버전 |
| `field` | 정확히 `app_key`, `secret_key`, `cano_enc` 중 하나 |
| 구분자 | ASCII `|`, 앞뒤 공백 없음 |
| 인코딩 | UTF-8, BOM·개행·마지막 구분자 없음 |

예시:

```text
kis-credentials|1|2001|1|demo|01|v1|app_key
kis-credentials|1|2001|1|demo|01|v1|secret_key
kis-credentials|1|2001|1|demo|01|v1|cano_enc
```

- AAD를 JSON 직렬화하지 않는다. 위 문자열 포맷을 사용한다.
- AAD는 별도 컬럼에 저장하지 않고 검증된 행 메타데이터와 대상 field discriminator로 재구성한다.
- AAD를 요청자나 LLM이 임의로 지정할 수 있게 하지 않는다.
- Java는 암호화·복호화 모두 `updateAAD(aadBytes)`를 `doFinal()` 전에 호출한다. Python은 두 동작 모두 같은 `aadBytes`를 전달한다.
- 한 행의 AAD 메타데이터를 바꾸려면 기존 값으로 먼저 복호화하고 새 값으로 세 필드를 모두 재암호화한다. 사용자 간 계좌 소유권 이전은 일반 수정 API로 허용하지 않는다.
- 기존 AAD 미사용 암호문을 본 버전으로 오인하지 않는다. 인증 실패 시 AAD 제거·변형 재시도는 금지한다.

#### `account_id`를 넣지 않는 이유 (2026-09-08 결정)

초안은 AAD에 `account_id`를 포함했다. 그러면 **암호화 시점에 행 ID가 필요**해서 Java가 `nextval()`로 시퀀스에서 ID를 미리 뽑고 `OVERRIDING SYSTEM VALUE`로 INSERT해야 한다. 평범한 JPA `save()`를 쓸 수 없다.

담당자가 습관대로 `save()`를 쓰면 AAD가 어긋나는데, **그 실패가 `InvalidTag` 하나로만 나타난다.** 키·IV·AAD·변조 중 무엇이 원인인지 구분되지 않아 디버깅 비용이 크다. 구현 난이도가 곧 사고 확률이다.

빼면서 잃는 것은 **같은 `user_id` + `ib_id` + `environment` + `acnt_prdt_cd`인 두 행 사이의 암호문 바꿔치기** 방어뿐이다. DB 쓰기 권한이 이미 있어야 가능한 공격이고, 그 조합이 겹치는 계좌를 한 사용자가 둘 등록하는 경우도 드물다.

> 계좌 단위 바인딩이 꼭 필요해지면 **애플리케이션이 생성하는 `account_uuid` 컬럼**을 AAD에 쓴다. identity 시퀀스를 건드리지 않고 같은 보호를 얻는다.

### 5.2 보호 범위의 한계

AAD는 같은 키로 만든 암호문의 다른 행·컬럼으로의 단순 복사를 감지한다. 같은 행의 과거 정상 스냅샷을 메타데이터까지 통째로 되돌리는 롤백 공격을 막지는 않는다. DB 무단 수정 방지, 접근 제어, 변경 감사, 백업 보호가 별도로 필요하다. 인증정보를 가진 MCP 런타임 자체가 장악된 상황까지 저장 암호화로 보호할 수는 없다.

## 6. 계좌번호와 거래 환경

- 온보딩에서 계좌번호 앞 8자리와 계좌상품코드 뒤 2자리를 입력받는다. UI에서 `01234567-01` 형태로 받아 서버에서 나누어도 되지만, 구분자는 정해진 `-`만 허용한다. 임의 문자를 모두 제거해 유효한 입력으로 만들지 않는다.
- `cano`는 ASCII 숫자 8자리로 검증한 후 `encrypted_account_number`에 암호화한다. 정수 변환하지 않는다.
- `account_product_code`는 ASCII 숫자 2자리로 저장한다. 누락 시 임의로 `01`을 채우지 않는다.
- `01`은 종합계좌 코드지만 모든 KIS 계좌의 코드가 `01`인 것은 아니다. 서비스가 지원하는 상품코드를 별도로 검증한다.
- `trading_environment`는 `real` / `demo`를 사용하며 누락을 거부한다. 실전 호출 실패 시 모의, 모의 실패 시 실전으로 자동 전환하지 않는다.
- KIS 도메인·TR_ID·토큰 캐시 구분은 이 환경값에 따라 서버의 고정 설정에서 선택한다. 사용자 입력 URL로 요청하지 않는다.
- KIS 호출 시 `encrypted_account_number` 복호화 결과를 `CANO`, 평문 `account_product_code`를 `ACNT_PRDT_CD`에 전달한다.
- DB의 계좌번호 암호화와 HTTPS는 각각 저장·전송 보호다. 요청에 계좌번호가 필요하다는 사실은 DB 평문 저장의 근거가 아니다.
- 계좌번호 평문을 DB의 별도 보조 컬럼에 중복 저장하지 않는다. 응답 화면에서는 필요 시 서버가 마스킹한 표시값만 제공한다.
- 랜덤 IV 암호문에 UNIQUE 제약을 걸어도 같은 계좌의 중복 등록을 막을 수 없다. 중복 등록 정책은 별도 설계하며 본 명세에는 검색용 해시를 추가하지 않는다.

## 7. 목표 스키마

다음은 **새 DB의 목표 DDL**이다. 기존 테이블에서 그대로 실행하는 마이그레이션 스크립트가 아니다. 기존 사용자·증권사 테이블과 JPA Auditing 시간 관리 원칙을 유지한다.

```sql
CREATE TABLE accounts (
    account_id      INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id         BIGINT      NOT NULL,
    ib_id           INTEGER     NOT NULL,

    trading_environment       VARCHAR(4)  NOT NULL,
    account_product_code      VARCHAR(2)  NOT NULL,

    encrypted_app_key          BYTEA       NOT NULL,
    encrypted_secret_key       BYTEA       NOT NULL,
    encrypted_account_number   BYTEA       NOT NULL,
    encryption_format_version  SMALLINT    NOT NULL DEFAULT 1,
    encryption_key_id          VARCHAR(32) NOT NULL,

    created_at      TIMESTAMP   NOT NULL,
    updated_at      TIMESTAMP   NOT NULL,

    CONSTRAINT ck_accounts_positive_ids
        CHECK (user_id > 0 AND ib_id > 0),
    CONSTRAINT ck_accounts_environment
        CHECK (trading_environment IN ('real', 'demo')),
    CONSTRAINT ck_accounts_product_code
        CHECK (account_product_code ~ '^[0-9]{2}$'),
    CONSTRAINT ck_accounts_crypto_version
        CHECK (encryption_format_version = 1),
    CONSTRAINT ck_accounts_key_id
        CHECK (encryption_key_id ~ '^v[1-9][0-9]{0,30}$'),
    CONSTRAINT ck_accounts_app_key_length
        CHECK (octet_length(encrypted_app_key) BETWEEN 29 AND 4124),
    CONSTRAINT ck_accounts_secret_key_length
        CHECK (octet_length(encrypted_secret_key) BETWEEN 29 AND 4124),
    CONSTRAINT ck_accounts_cano_length
        CHECK (octet_length(encrypted_account_number) = 36),

    CONSTRAINT uk_accounts_user
        UNIQUE (user_id),

    CONSTRAINT fk_accounts_user
        FOREIGN KEY (user_id) REFERENCES users (user_id)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_accounts_ib
        FOREIGN KEY (ib_id) REFERENCES ibs (ib_id)
        ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE INDEX idx_accounts_ib ON accounts (ib_id);
```

변경 요약:

| 구분 | 변경 |
|---|---|
| 삭제 | `key_iv` — 기존 데이터 전환 완료 후 제거 |
| rename | `app_key`, `secret_key`, `cano_enc` → `encrypted_*`; 메타데이터도 명확한 이름으로 변경 |
| 제약 | 사용자당 정확히 한 accounts 행: `UNIQUE (user_id)` |

`ON UPDATE CASCADE`는 원본과의 구조적 호환을 위해 유지했지만 AAD에 쓰는 ID를 운영 중 변경해도 된다는 뜻은 아니다. 사용자·증권사·계좌 PK를 불변으로 취급한다. 향후 암호화 형식 버전을 추가할 때는 CHECK 제약과 양쪽 구현을 함께 변경한다.

## 8. 신규 등록과 읽기 절차

### 8.1 Java 신규 등록

1. 로그인 사용자와 요청 권한을 검증한다. `user_id`는 요청 본문을 신뢰하지 않고 인증 컨텍스트에서 얻는다.
2. KIS 증권사 설정, 거래 환경, 상품코드, 앱키·시크릿 및 계좌번호를 검증한다. 필요한 KIS 연결 검증은 거래를 발생시키지 않는 방법을 사용한다.
3. 현재 `encryption_key_id`와 `encryption_format_version = 1`을 확정한다.
4. 각 컬럼별 AAD와 새로운 IV를 사용해 세 필드를 암호화한다. **AAD 구성요소가 전부 INSERT 이전에 정해지므로 행 ID를 미리 잡을 필요가 없다.**
5. 세 암호문과 모든 메타데이터를 한 트랜잭션으로 저장한다. `account_id`는 DB가 채운다. 시간값은 기존 Auditing 정책에 맞게 채운다.
6. 응답에는 계좌 참조 ID와 허용된 표시값만 반환한다. 평문 키·암호문·AES 키를 반환하지 않는다.

AAD에 `account_id`가 없으므로 **ID를 미리 예약할 필요가 없다.** 평범한 JPA `save()`
또는 일반 INSERT로 저장하고 `account_id`는 DB가 채우게 둔다.

```sql
INSERT INTO public.accounts (
    user_id, ib_id, trading_environment, account_product_code,
    encrypted_app_key, encrypted_secret_key, encrypted_account_number,
    encryption_format_version, encryption_key_id,
    created_at, updated_at
)
VALUES (
    :user_id, :ib_id, :trading_environment, :account_product_code,
    :encrypted_app_key, :encrypted_secret_key, :encrypted_account_number,
    :encryption_format_version, :encryption_key_id,
    :created_at, :updated_at
);
```

- `nextval()` 예약과 `OVERRIDING SYSTEM VALUE`는 **더 이상 필요하지 않다.** 초안이 이걸
  요구한 이유는 AAD의 `account_id` 하나였고, 그 항목을 뺐다(5.1 참조).
- 임시 평문, 빈 암호문, `NULL` 인증정보를 먼저 INSERT해서 ID를 얻는 방식은 여전히 금지한다.
  이제는 그럴 이유 자체가 없다.
- 세 암호문과 메타데이터는 한 트랜잭션으로 저장한다.

### 8.2 Python MCP 읽기

1. 서버가 검증한 호출자 신원으로 계좌 접근 권한을 확인한다.
2. `WHERE account_id = :account_id AND user_id = :authenticated_user_id` 조건으로 한 행의 암호문과 메타데이터를 함께 조회한다. LLM이 제공한 `user_id`를 소유권 근거로 삼지 않는다.
3. 지원 버전·메타데이터·암호문 길이를 검증하고 `encryption_key_id`를 키 맵에서 조회한다. AAD를 만들 때는 이 값을 기존 `key_id` 위치에 사용한다.
4. DB 바이트 값을 `bytes`로 정규화한다. 드라이버가 `memoryview`를 반환하면 `bytes(value)`로 변환한다. `BYTEA`에 `base64.b64decode()`를 적용하지 않는다.
5. 각 컬럼의 AAD를 재구성하고 IV/CT+Tag를 분리해 복호화한다.
6. 태그 검증 완료 후 strict UTF-8 디코딩과 계좌번호 8자리 검증을 수행한다.
7. KIS 요청에 필요한 인증정보가 모두 검증되었을 때만 호출한다. 한 필드라도 실패하면 요청을 중단한다.
8. 결과에서 필요한 잔고·주문 조회 정보만 반환한다. 응답 원문에 계좌번호 등이 포함되어 있으면 제거 또는 마스킹한다.

복호화 API를 ‘임의 암호문을 넣으면 평문을 반환하는’ 공개 MCP tool로 만들지 않는다. 인증된 업무 tool 내부의 서버 전용 함수로 제한한다.

## 9. Java·Python 핵심 호출 예시

아래는 2~5절의 입력 검증과 키 선택을 완료한 뒤 실행하는 **핵심 호출 예시**다. 완성된 서비스 클래스나 배포 코드가 아니며 예외를 11절 정책에 맞게 처리해야 한다.

### 9.1 Java

```java
// keyBytes: Base64 디코딩 후 검증한 32바이트
// aadBytes: 5절 규칙으로 만든 바이트. plaintextBytes: UTF-8 평문
byte[] iv = new byte[12];
new java.security.SecureRandom().nextBytes(iv);

javax.crypto.Cipher cipher =
    javax.crypto.Cipher.getInstance("AES/GCM/NoPadding");
cipher.init(
    javax.crypto.Cipher.ENCRYPT_MODE,
    new javax.crypto.spec.SecretKeySpec(keyBytes, "AES"),
    new javax.crypto.spec.GCMParameterSpec(128, iv) // 128은 비트 단위
);
cipher.updateAAD(aadBytes);
byte[] ctAndTag = cipher.doFinal(plaintextBytes);
byte[] stored = java.nio.ByteBuffer.allocate(12 + ctAndTag.length)
    .put(iv).put(ctAndTag).array();
```

```java
// stored의 길이·메타데이터 검증 완료 후
byte[] iv = java.util.Arrays.copyOfRange(stored, 0, 12);
byte[] ctAndTag = java.util.Arrays.copyOfRange(stored, 12, stored.length);
javax.crypto.Cipher cipher =
    javax.crypto.Cipher.getInstance("AES/GCM/NoPadding");
cipher.init(
    javax.crypto.Cipher.DECRYPT_MODE,
    new javax.crypto.spec.SecretKeySpec(keyBytes, "AES"),
    new javax.crypto.spec.GCMParameterSpec(128, iv)
);
cipher.updateAAD(aadBytes);
byte[] plaintextBytes = cipher.doFinal(ctAndTag);

// 잘못된 UTF-8을 대체문자로 숨기지 않고 실패시킨다.
String plaintext = java.nio.charset.StandardCharsets.UTF_8.newDecoder()
    .onMalformedInput(java.nio.charset.CodingErrorAction.REPORT)
    .onUnmappableCharacter(java.nio.charset.CodingErrorAction.REPORT)
    .decode(java.nio.ByteBuffer.wrap(plaintextBytes)).toString();
```

표준 `javax.crypto.Cipher`는 위 단일 `doFinal(plaintextBytes)` 호출에서 `CT || Tag`를 반환한다. 태그를 따로 계산·추가하지 않는다. `update()`로 분할 처리하는 별도 구현을 사용한다면 모든 출력 조각을 순서대로 모아야 하므로 본 경로에서는 분할 호출을 사용하지 않는다. `Cipher` 인스턴스를 동시 요청이 공유하지 않는다.

### 9.2 Python

```python
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# stored_bytes, key_bytes, aad_bytes는 앞 절의 검증을 완료한 값
iv = stored_bytes[:12]
ct_and_tag = stored_bytes[12:]
plaintext_bytes = AESGCM(key_bytes).decrypt(iv, ct_and_tag, aad_bytes)
plaintext = plaintext_bytes.decode("utf-8", errors="strict")
```

테스트 벡터 생성 도구는 `AESGCM(key_bytes).encrypt(iv, plaintext_bytes, aad_bytes)`를 사용한다. 이 결과도 `CT || Tag`이므로 IV만 앞에 붙인다. MCP 운영 코드에 테스트용 고정 IV를 기본값으로 넣지 않는다.

## 10. 갱신·키 회전

한 행의 `app_key`, `secret_key`, `cano_enc`는 **모두 그 행의 `key_id` 키**로 암호화되어야 한다. 같은 행에 서로 다른 키 버전의 암호문을 섞지 않는다.

일반 인증정보 갱신도 단순화를 위해 세 필드를 현재 키로 다시 암호화하는 경로로 통일한다. 변경하지 않는 필드는 기존 값으로 복호화해 함께 재암호화하며 매번 새 IV를 사용한다.

키 회전 절차:

1. 새로운 원본 키를 생성해 새 `key_id`로 Java와 MCP에 먼저 배포한다. 이전 키는 유지한다.
2. 양쪽이 새 키를 읽을 수 있는지 확인한 뒤 Java의 현재 암호화 키를 새 버전으로 전환한다.
3. 작은 배치로 기존 행을 `SELECT ... FOR UPDATE` 등으로 잠그고 읽는다.
4. 기존 키·기존 AAD로 세 필드를 복호화한다.
5. 새 `key_id`가 포함된 AAD와 각자 새 IV로 세 필드를 재암호화한다.
6. 세 암호문·`key_id`·`updated_at`을 **한 트랜잭션**으로 갱신한다. 어느 하나라도 실패하면 그 행 전체를 롤백한다.
7. 계좌 정보 수정 경로도 같은 행 잠금 규칙을 사용한다. 회전 작업이 사용자의 새 변경을 덮어쓰지 않게 한다.
8. 이전 키 사용 행이 없고, 이전 키를 사용하는 쓰기 프로세스도 없으며, 백업 복구 정책상 이전 키가 더 이상 필요 없는지 확인한 뒤 폐기한다.

DB의 이전 버전 행이 0건이라는 이유만으로 백업 복구에 필요한 키까지 즉시 없애지 않는다. 반대로 데이터 폐기가 목적이라면 복구 불가능해지는 범위와 별도 보관된 키 사본까지 확인한다. KIS 앱키·시크릿의 폐기/재발급은 AES 저장 키 폐기와 별개의 작업이다.

## 11. 오류 처리와 비밀정보 보호

외부 호출자에게는 세부 암호학적 원인을 노출하지 않는다. 아래 내부 코드는 진단용이며 **MCP 표준 오류 코드가 아니라 프로젝트 애플리케이션 코드**다.

| 내부 분류 | 의미 | 처리 |
|---|---|---|
| `KEY_CONFIG_INVALID` | 키 Base64·길이·현재 키 설정 오류 | 기동/배포 검증 실패, 운영 알림 |
| `KEY_NOT_FOUND` | 저장된 키 ID가 키 맵에 없음 | 즉시 실패, 운영 알림 |
| `CRYPTO_VERSION_UNSUPPORTED` | 지원하지 않는 형식 버전 | 즉시 실패, 자동 추측 금지 |
| `CIPHERTEXT_FORMAT_INVALID` | 암호문 길이·타입·메타데이터 오류 | 즉시 실패 |
| `CREDENTIAL_INTEGRITY_FAILED` | GCM 인증 태그 불일치 | 즉시 실패, 평문 사용·KIS 호출 금지 |
| `CREDENTIAL_PLAINTEXT_INVALID` | UTF-8 또는 복호화 후 필드 검증 오류 | 즉시 실패 |

- 계좌 인증정보를 사용할 수 없는 외부 업무 응답은 `AUTH_FAILED`와 `계좌 인증정보를 사용할 수 없습니다.`로 통일한다. 이는 무조건 HTTP 401로 매핑하거나 사용자 비밀번호 오류로 처리하라는 뜻이 아니다.
- 계좌 미존재·타인 계좌에 대해서는 같은 접근 거부 정책을 적용해 타인의 계좌 존재를 노출하지 않는다. 암호화 오류보다 소유권 검증을 먼저 한다.
- 내부에는 요청 추적 ID와 안전한 오류 분류 정도만 기록한다. 예외 객체·요청/응답 전체 덤프는 기록하지 않는다.
- Python `InvalidTag`와 Java `AEADBadTagException`만으로 잘못된 키·IV·AAD·변조 중 어느 원인인지 확정할 수 없다. 인증 실패를 무조건 ‘DB 변조’로 단정하지 않는다.
- 로그·예외 메시지·트레이스·APM·HTTP 클라이언트 디버그에서 평문 앱키, 시크릿, AES 키, 토큰, 계좌번호와 원문 인증 헤더/본문/쿼리를 제외한다. 운영 암호문도 일반 로그에 남기지 않는다.
- 프로세스 메모리·덤프 접근을 제한하고 평문 생존 시간을 최소화한다. Java/Python 문자열의 완전한 메모리 삭제를 보장한다고 설명하지 않는다.

## 12. 테스트 벡터 및 검증

### 12.1 공개 테스트 벡터

다음 키·평문·계좌번호는 모두 공개 테스트 전용 값이다. 실제 KIS 발급값이 아니다. 테스트 격리 환경에서는 `key_id=v1`을 아래 키에 매핑한다. 운영 키 맵과 절대 공유하지 않는다. 각 고정 키/IV 조합은 여기 지정한 한 테스트 입력에만 사용한다.

```json
{
  "crypto_version": 1,
  "key_id": "v1",
  "key_base64": "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=",
  "user_id": 2001,
  "ib_id": 1,
  "environment": "demo",
  "acnt_prdt_cd": "01",
  "vectors": [
    {
      "field": "app_key",
      "plaintext_utf8": "TEST_APP_KEY",
      "iv_hex": "000102030405060708090a0b",
      "aad_utf8": "kis-credentials|1|2001|1|demo|01|v1|app_key",
      "stored_value_base64": "AAECAwQFBgcICQoLE0eFT5qkkkvSCtLSSm7XkaQKtuODsqIB4gC/jA=="
    },
    {
      "field": "secret_key",
      "plaintext_utf8": "TEST_SECRET_KEY",
      "iv_hex": "0c0d0e0f1011121314151617",
      "aad_utf8": "kis-credentials|1|2001|1|demo|01|v1|secret_key",
      "stored_value_base64": "DA0ODxAREhMUFRYXzLs6jCAluRBlbxyK2s5/7LAYRO6VwP8rN7X9XQIbUQ=="
    },
    {
      "field": "cano_enc",
      "plaintext_utf8": "01234567",
      "iv_hex": "18191a1b1c1d1e1f20212223",
      "aad_utf8": "kis-credentials|1|2001|1|demo|01|v1|cano_enc",
      "stored_value_base64": "GBkaGxwdHh8gISIjIy5yI+98U3hDdV2+RAI3NTqOnp4QxFsM"
    }
  ]
}
```

`iv_hex`는 사람이 비교하기 위한 테스트 표시다. 운영 키 저장을 Hex로 바꾸라는 의미가 아니다. DB에 넣을 때는 `stored_value_base64`를 한 번 디코딩한 바이트를 바인딩한다. fixture만으로 KIS API를 호출하지 않는다.

### 12.2 수용 테스트

| ID | 검증 | 기대 결과 |
|---|---|---|
| T01 | Python이 세 벡터를 재암호화·복호화 | 바이트와 평문 완전 일치 |
| T02 | Java가 같은 세 벡터를 재암호화·복호화 | Python 결과와 완전 일치 |
| T03 | IV·CT·Tag를 각각 1비트 변경 | 인증 실패, KIS 호출 0회 |
| T04 | 잘못된 원본 키·AAD·컬럼명·계좌 ID·사용자 ID | 인증 실패 |
| T05 | AAD 누락, 실전/모의 또는 상품코드 변경 | 인증 실패 |
| T06 | 존재하지 않는 key_id 또는 지원하지 않는 버전 | 즉시 실패, fallback 없음 |
| T07 | 짧거나 너무 긴 암호문, 잘못된 계좌번호 길이 | 사전 검증 실패 |
| T08 | 잘못된 Base64, 키 길이 16/24/31/33바이트 | 키 설정 검증 실패 |
| T09 | 선행 0 계좌번호와 한글 포함 UTF-8 테스트 | 원본 바이트·문자열 보존 |
| T10 | 운영 암호화 경로 반복·동시 호출 | 매번 보안 난수 IV 생성, 테스트에서 중복 없음 |
| T11 | Java → PostgreSQL BYTEA → Python | 원시 바이트 손실·중복 Base64 변환 없음 |
| T12 | 키 회전 도중 고의 오류 | 세 암호문과 key_id 모두 이전 상태로 롤백 |
| T13 | 회전과 일반 갱신 동시 수행 | 부분 변경·이전 값 덮어쓰기 없음 |
| T14 | 타인 account_id 요청 | 복호화·KIS 호출 전에 접근 거부 |
| T15 | 정상·실패·디버그·APM 경로 | 민감정보가 로그·응답에 없음 |

T10의 유한한 테스트 통과가 IV 유일성을 수학적으로 증명하지는 않는다. 운영 IV 생성 경로 검토와 키 사용량 관리가 함께 필요하다.

수행한 검증 결과:

| 검증 환경 | 시점 | 결과 |
|---|---|---|
| Python cryptography | 2026-09-08 | ✅ 벡터 3종 복호화·재암호화 **바이트 일치**. 변조·잘못된 키·AAD 불일치·누락 등 음성 조건 확인 (테스트 65개) |
| PostgreSQL 16 (로컬) | 2026-09-08 | ✅ **목표 DDL 실제 실행.** BYTEA 왕복, CHECK 제약 동작, 난수 IV 암호문 저장→조회→복호화 성공 |
| PostgreSQL 왕복 음성 | 2026-09-08 | ✅ 다른 `user_id` 행으로 이식 시도 거부, `app_key` 암호문을 `secret_key` 자리에 넣기 거부 |
| OpenJDK 17 | — | ⬜ **재검증 필요.** AAD 형식에서 `account_id`를 뺐으므로 이전 결과는 무효다 |

> ⚠️ **AAD 변경(2026-09-08) 이전에 만든 벡터·검증 결과는 쓰지 않는다.** §12.1 벡터는
> 변경 후 재생성한 값이고, MCP 레포의 `scripts/crypto_vectors.py` 가 같은 값을
> 독립적으로 재현하는 것으로 확인했다.

이 결과는 명세의 바이트 호환성, 음성 테스트, 로컬 PostgreSQL 왕복에 한정한다.
**Java 구현, 서비스 DB·JPA 연동, MCP↔KIS 통합, 동시 갱신·키 회전, 로그 보호 테스트는
아직 수행하지 않았다.** 해당 항목은 팀 구현 후 완료해야 한다.

### 12.3 MCP 측 구현 현황 (2026-09-08)

| 항목 | 위치 |
|---|---|
| 복호화·AAD 조립·키 로딩 | `AI/mcp-server/app/auth/crypto.py` |
| 벡터 생성기 | `AI/mcp-server/scripts/crypto_vectors.py` |
| 벡터 픽스처 | `AI/mcp-server/tests/fixtures/crypto/interop_vectors.json` |
| 테스트 65개 | `AI/mcp-server/tests/unit/test_crypto_interop.py` |

`uv run python scripts/crypto_vectors.py` 로 픽스처와 코드가 일치하는지 확인할 수 있다.
**AAD 규약이 바뀌면 여기서 바로 잡힌다.**

## 13. 기존 스키마/데이터 전환

### 13.1 보존할 데이터가 없는 개발 DB

팀이 데이터 폐기를 승인한 경우에만 DB 마이그레이션 도구로 목표 스키마를 반영하고 테스트 인증정보를 다시 등록한다. 이 문서는 DB 초기화나 기존 데이터 삭제를 실행하지 않는다.

### 13.2 보존할 데이터가 있는 경우

1. 기존 Java 암호화 코드를 확인한다. `key_iv` 하나만 보고 저장 형식·태그 위치·AAD·키를 추측하지 않는다.
2. 기존 데이터를 복호화할 수 있는 키와 형식이 확보되었는지 확인한다. 불가능하면 임의 변환하지 말고 사용자 재등록 절차를 마련한다.
3. 암호문·메타데이터용 신규 컬럼을 병행 추가하는 별도 버전 마이그레이션을 작성한다. 기존 암호문과 `key_iv`는 즉시 삭제하지 않는다.
4. 기존에 없는 계좌번호·상품코드·거래 환경은 검증된 출처 또는 사용자 입력으로 확보한다. `00000000`, 임의의 `01`, 추측한 환경값으로 채우지 않는다.
5. 관리되는 전환 작업에서 기존 형식으로 복호화한 뒤 이 명세의 키·새 IV·AAD로 재암호화한다. 신규 형식 여부를 명시적으로 표시하고 정상 읽기 경로의 인증 실패 fallback은 만들지 않는다.
6. 전환 중에는 해당 쓰기를 통제하거나 행 잠금·이중쓰기의 정합성 전략을 정의한다. 완료한 행의 Java/Python 복호화와 실제 필요한 조회를 검증한다.
7. 모든 대상 행과 양쪽 코드 전환이 확인된 후 신규 컬럼 이름·NOT NULL·CHECK 제약을 최종 반영하고, 기존 `key_iv` 및 구형 컬럼은 승인된 후속 마이그레이션에서 제거한다.
8. 기존 데이터에서 동일 키/IV 재사용이 확인되었다면 취약점 대응 대상으로 평가한다. 단순 포맷 변경이 과거 유출을 없애지는 않는다. 노출 가능성이 있다면 KIS 앱키·시크릿 폐기/재발급도 별도 검토한다.

## 14. 팀 전달 및 완료 기준

- [ ] 본 명세의 AAD 사용·계좌번호 암호화 정책을 팀이 확인했다.
- [ ] Java·Python의 키 설정명과 키 버전 맵을 통일했다.
- [ ] 목표 스키마와 기존 데이터 전환 마이그레이션을 구분했다.
- [ ] Java 등록 경로에서 AAD용 계좌 ID를 안전하게 사전 할당한다.
- [ ] Python에서 공통 벡터와 복호화 테스트를 먼저 작성한다.
- [ ] Java가 같은 벡터를 양방향 검증하고 운영 암호화 경로를 구현한다.
- [ ] 키 회전·소유권·오류·로그 관련 테스트를 수행한다.
- [ ] Java → DB → Python 통합 테스트를 통과한다.
- [ ] 실제 키·실제 인증정보가 fixture, Git, 문서, 로그에 없는지 검사한다.
- [ ] 키 폐기와 백업 복구 책임자를 정한다.

## 15. 공식 근거와 프로젝트 결정의 구분

아래 공식 자료는 암호화 API 동작, IV 유일성, DB identity 처리와 KIS 필드 의미를 확인하는 근거다. AAD 문자열 형식, 오류 코드, 암호화 호출 한도, 입력 한도, 컬럼명과 운영 절차는 본 프로젝트에서 정한 구현 계약이다. 특정 법률의 암호화 의무를 판정하는 문서는 아니다.

- [NIST SP 800-38D: GCM 명세](https://csrc.nist.gov/pubs/sp/800/38/d/final) — 같은 키에서의 IV 유일성 및 인증 암호화 구조.
- [Oracle Java 17 Cipher](https://docs.oracle.com/en/java/javase/17/docs/api/java.base/javax/crypto/Cipher.html) — 태그 결합, AAD 호출 순서, 인증 실패 예외.
- [Python cryptography AESGCM](https://cryptography.io/en/stable/hazmat/primitives/aead/#cryptography.hazmat.primitives.ciphers.aead.AESGCM) — CT 뒤 16바이트 태그, AAD, InvalidTag.
- [KIS 공식 잔고조회 예제](https://github.com/koreainvestment/open-trading-api/blob/main/examples_llm/domestic_stock/inquire_balance/inquire_balance.py) — CANO, ACNT_PRDT_CD 및 실전/모의 구분.
- [KIS 공식 계좌 설정 예제](https://github.com/koreainvestment/open-trading-api/blob/main/kis_devlp.yaml) — 계좌번호 8-2 체계와 상품코드 예시.
- [PostgreSQL INSERT](https://www.postgresql.org/docs/current/sql-insert.html) — identity 컬럼의 OVERRIDING SYSTEM VALUE.
- [PostgreSQL 시퀀스 함수](https://www.postgresql.org/docs/current/functions-sequence.html) — nextval 및 롤백 시 결번.
- [PostgreSQL 시스템 정보 함수](https://www.postgresql.org/docs/current/functions-info.html) — pg_get_serial_sequence.
- [OWASP Cryptographic Storage](https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html) — 위협 모델, 저장 암호화, 키 분리·회전.
