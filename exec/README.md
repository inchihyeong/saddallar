# 사달라(SADALLAR) 프로젝트 제출 산출물

이 폴더는 특화 프로젝트 제출용 포팅 자료입니다. 소스 코드는 저장소의 `Dev`(Backend·AI·Infra)와 `Dev_FE`(Frontend) 브랜치를 사용합니다.

## 작성 기준

| 구분 | 기준 |
|---|---|
| 작성일 | 2026-09-28 (Asia/Seoul) |
| Backend·AI·Infra | `origin/Dev` / `84417fa2f45bcc5e4a9bff37b8570ea7220d681e` |
| Frontend | `origin/Dev_FE` / `10905841cbf3b45477c91b6373a4e164d434e718` |
| 서비스 URL | `https://saddallar.site` |
| API URL | `https://api.saddallar.site` |

## 파일 안내

1. [01_포팅_매뉴얼.md](./01_포팅_매뉴얼.md): 개발 환경, 환경 변수, 빌드·배포, DB 연결 및 운영 유의사항
2. [02_외부_서비스_정보.md](./02_외부_서비스_정보.md): Google OAuth, 한국투자증권, SSAFY GMS, Vercel, AWS/GitLab 연동 절차
3. [03_DB_덤프.sql](./03_DB_덤프.sql): 최신 Flyway 마이그레이션을 순서대로 합친 PostgreSQL 스키마·기준정보 복원본
4. [04_시연_시나리오.md](./04_시연_시나리오.md): 발표 전 준비, 화면별 클릭 위치, 정상·예외 시연 순서

## 보안 주의

- 이 폴더에는 실제 비밀번호, API Key, OAuth Secret, JWT Secret, 계좌번호, 사용자 데이터가 없습니다.
- `<...>` 표시는 배포 환경에서 Secret 또는 CI/CD Variable로 주입해야 하는 값입니다.
- 실제 값은 GitLab의 Masked/Protected 변수, Vercel Environment Variable, Kubernetes Secret으로만 관리합니다.
- 제출 전에 `git grep -nE '(BEGIN (RSA|OPENSSH) PRIVATE KEY|sk-[A-Za-z0-9]|password=.+)' -- exec` 등으로 비밀값 혼입 여부를 다시 확인합니다.

## 가장 짧은 실행 순서

```bash
# Frontend
cd FE
npm ci
npm run build

# Backend
cd ../BE
./gradlew test
./gradlew bootJar

# AI
cd ../AI/agent-server && uv sync --locked --dev && uv run pytest
cd ../mcp-server && uv sync --locked --dev && uv run pytest
```

운영 배포는 로컬 명령 대신 `Dev` push로 생성되는 GitLab Pipeline과 `Dev_FE`에 연결된 Vercel 프로젝트를 사용합니다. 자세한 순서와 수동 승인 항목은 포팅 매뉴얼을 따릅니다.
