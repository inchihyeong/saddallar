# 사달라 SRE 실험 harness (P0)

## 목적과 공통 원칙

SRE capacity, recovery, HA, correctness 실험 코드를 관리한다. 현재 P0 범위는 다음과 같다.

- Backend 인증 Chat 목록 workload capacity
- Backend overload 후 사용자 SLO recovery 관찰
- CNPG planned primary switchover under continuous writes

기준 low-cost profile은 Backend 1, Agent Server 1, Agent Worker 1, MCP Server 1, Redis 1, CNPG 3 / HA-SYNC다. `SRE_SYSTEM_PROFILE=low-cost|ha`는 결과를 구분하는 metadata tag이며 배포 구성을 자동 검증하지 않으므로 run 전에 사람이 replica와 CNPG 상태를 확인한다. 같은 harness를 나중에 HA profile에서도 재사용한다. AI Worker capacity는 이번 P0 범위에서 제외한다.

k6 binary는 repository에 저장하지 않고 로컬 WSL2에 별도 설치한다. 부하는 로컬 PC에서 발생시킨다. Backend, DB, Kafka 등 내부 시스템은 실제 실험 대상 환경을 사용한다. KIS, LLM 등 외부 시스템 호출이 포함되는 경로는 성능 실험에서 제외하고 Mock/Stub을 사용한다. Secret은 역할별 로컬 env 파일에만 두고 Git에 commit하지 않는다. k6는 dotenv 파일을 자동 로드하지 않는다.

공통 production guard는 production host `api.saddallar.site`를 코드 상수로 판별한다. 해당 host는 `SRE_ALLOW_PROD=true` 없이는 거부한다. `BASE_URL`은 HTTPS여야 하며 TLS 검증을 끄지 않는다. `EXPECTED_HOST`는 추가 typo guard다. Token이나 민감 response body는 출력하지 않는다. production run에는 별도 승인, 관찰 담당자, 수동 중단 기준을 준비한다.

Raw output은 `tests/sre/results/` 아래에 저장하고 Git에서 추적하지 않는다. 매 run마다 고유한 `RUN_ID`와 새 결과 디렉터리를 사용한다. 최종 분석과 그래프는 이후 `docs/`에 정리한다.

## API contract와 계정 분리

`GET /api/v1/chats?size=20`은 JWT 인증이 필요하다. `ChatController`는 인증된 사용자 ID로 조회하고, service/repository는 그 사용자의 삭제되지 않은 Chat을 최신 ID 순서로 반환한다. 성공 응답은 HTTP 200 및 `{ "success": true, "data": { "chats": [...], "nextCursor": ..., "hasNext": ... } }` 형식이다. B1 전용 사용자에 seed 30개를 넣으면 첫 페이지 20개와 `hasNext == true`가 기대된다.

이 목록 GET 경로는 DB 조회만 수행한다. 메시지 전송 API와 분리되어 있어 AI/Kafka 경로에 들어가지 않으며 KIS, LLM, MCP 외부 호출이 없다. `POST /api/v1/chats`는 실제 `{ "message": "..." }` contract로 제목을 만들고 Chat만 저장해 HTTP 201을 반환한다. B1 seed 생성은 이 application API를 사용한다.

B1과 DB-SWITCH는 완전히 다른 OAuth 계정을 사용한다. B1 user는 `[SRE-B1-SEED]` fixture를 보유하며 DB writer는 현재 계정에 해당 prefix가 있으면 시작을 거부한다. 반대로 B1 capacity/recovery의 `setup()`은 `/api/v1/users/me` 이메일과 설정된 B1 email을 비교하고, 첫 20개 title이 전부 seed prefix인지 검사한다. 각 역할별 예시 파일 중 하나를 복사해 로컬 파일로 만들고, 한 번에 한 역할의 파일만 source한다.

```bash
cp tests/sre/env/.env.b1.example tests/sre/env/.env.b1
# 또는 DB-SWITCH 계정은 별도 파일을 사용한다.
cp tests/sre/env/.env.dbswitch.example tests/sre/env/.env.dbswitch
chmod 600 tests/sre/env/.env.b1 tests/sre/env/.env.dbswitch
```

테스트 사용자는 정상 Google OAuth로 로그인하고 사람이 fresh access token을 준비한다. 자동 JWT 발급이나 인증 우회는 없다. 현재 기본 access token TTL은 30분(`access-exp-ms: 1800000`)이므로 배포 환경 설정을 확인하고 전체 run, graceful stop, setup/preflight, safety margin을 포함해 충분히 남은 token을 쓴다. JWT `exp` preflight는 payload decoding만 수행하고 signature를 검증하지 않는다. Backend가 실제 signature와 만료를 검증한다. 401/403 또는 run 도중 token 만료는 SUT capacity 결과가 아니라 authentication-invalid run이다.

## B1 seed 준비

`prepare-backend-capacity-seed.py`는 B1 전용 사용자에 `[SRE-B1-SEED] chat-001`부터 `chat-030`까지 30개를 application API로 준비한다. 같은 계정에서 전체 Chat을 cursor pagination해 기존 정확한 제목은 건너뛴다. 외부 서비스는 호출하지 않는다. Seed mutation에는 `--apply`, production host에는 별도 `SRE_ALLOW_PROD=true`가 필요하다. cleanup은 정확히 일치하는 빈 seed Chat만 soft-delete하고 User를 삭제하지 않는다.

```bash
set -a
source tests/sre/env/.env.b1
set +a

python3 tests/sre/scripts/prepare-backend-capacity-seed.py prepare  # network-free dry-run
python3 tests/sre/scripts/prepare-backend-capacity-seed.py prepare --apply
python3 tests/sre/scripts/prepare-backend-capacity-seed.py cleanup  # network-free dry-run
python3 tests/sre/scripts/prepare-backend-capacity-seed.py cleanup --apply --confirm-cleanup
```

Capacity/recovery 실험 중 seed Chat을 추가·삭제·수정하거나 메시지를 보내지 않는다. B1 user는 새 전용 계정이어야 최신순 첫 페이지가 seed 30개로 고정된다.

## Backend capacity (B1)

이 실험의 측정 의미는 **authenticated Chat-list workload capacity**다. Backend 전체 최대 TPS나 DB read capacity를 뜻하지 않는다. 한 번의 k6 run은 고정 arrival rate 하나만 측정하고 `RATE`를 바꾸어 각 단계와 반복을 독립 실행한다.

필수 설정은 `BASE_URL`, `RUN_ID`, `SRE_SYSTEM_PROFILE`, `SRE_TEST_USER_EMAIL`이다. Token은 persistent auth state에서 가져온다. 최초 bootstrap에는 raw `ACCESS_TOKEN`(Bearer prefix 제외)과 `REFRESH_TOKEN` cookie 값이 필요하다. `CHAT_PAGE_SIZE`는 실제 실험 contract상 20으로 고정한다. `RATE` 기본값은 1 req/s, `DURATION`은 60s, `HTTP_TIMEOUT`은 10s, `GRACEFUL_STOP`은 기본적으로 `HTTP_TIMEOUT`, `TOKEN_SAFETY_MARGIN`은 60s다. setup의 두 GET timeout도 JWT TTL 계산에 포함한다.

Token state 기본 경로는 repository 바깥의 `~/.local/state/saddallar-sre/b1-auth.json`이다. 전용 디렉터리는 mode `0700`, state 파일은 `0600`으로 저장하며, state가 이미 있으면 `.env.b1`의 오래된 token보다 state를 우선한다. `--auth-state-file <path>`로 위치를 바꿀 수 있다.

최초 한 번은 B1 전용 Google OAuth 계정으로 로그인해 `ACCESS_TOKEN`과 `refreshToken` cookie 값을 확보하고 ignored `.env.b1`에 입력한 다음 bootstrap한다.

~~~bash
python3 tests/sre/scripts/bootstrap-b1-auth.py \
  --env-file tests/sre/env/.env.b1
~~~

Bootstrap은 JWT subject와 credential 형식을 검사하고 private state를 atomic write한다. 성공을 확인한 뒤 `.env.b1`에서 `ACCESS_TOKEN`과 `REFRESH_TOKEN` 값을 직접 지워도 된다. bootstrap script는 token을 출력하지 않는다.

Backend 계약은 body 없는 `POST /api/v1/auth/refresh`에 `refreshToken` HttpOnly cookie를 보내고, JSON `accessToken`과 새 `Set-Cookie` refresh token을 받는 방식이다. refresh token은 쓸 때마다 회전되며 이전 값은 폐기된다. cookie path는 `/api/v1/auth`, SameSite는 Lax, Secure는 Backend 설정에 따르고, 현재 설정의 access TTL은 30분·refresh TTL은 14일이다. Single runner와 campaign은 매 run 시작 전에 TTL을 검사하고, 부족하면 기존 refresh endpoint를 호출해 응답의 access/refresh token을 검증한 뒤 k6보다 먼저 state에 atomic 저장한다. 저장이 실패하면 k6 load를 시작하지 않는다. 한 k6 run 안에서는 token을 고정한다. state가 corrupt하거나 permission이 안전하지 않으면 env fallback 없이 `AUTH_STATE_INVALID`로 fail closed한다. Refresh 후 JWT subject가 바뀌면 중단하고, 각 k6 `setup()`의 `/api/v1/users/me` 이메일 검사도 load 시작 전에 B1 identity를 확인한다.

Capacity `PRE_ALLOCATED_VUS` 기본값은 `max(10, RATE × 3)`이고 `MAX_VUS` 기본값은 `PRE_ALLOCATED_VUS`다. 이 값은 시작점이지 절대 공식이 아니다. 필요한 VU는 대략 `arrival rate × iteration duration + safety margin`으로 늘어난다. 본 측정에서는 dynamic maxVUs 확대보다 충분한 VU를 사전 확보하는 방식을 우선한다.

`setup()`은 부하 시작 전에 다음을 검사한다.

- `/api/v1/users/me`의 이메일이 설정한 B1 계정과 일치
- `GET /api/v1/chats?size=20` 성공, 정확히 20개 반환, `hasNext == true`
- 반환된 20개 `chatTitle` 모두 `[SRE-B1-SEED]` prefix로 시작

setup HTTP 요청은 `phase=setup`, 부하 요청은 `phase=load` tag를 받는다. Capacity의 `checks`, `http_req_failed`, 성공 latency threshold는 `phase=load`만 대상으로 한다. Successful custom metric도 부하 함수에서만 기록된다. 기본 `http_req_duration` summary에는 setup sample도 보일 수 있으므로 진단용으로만 보고, load SLO latency는 `sre_successful_request_duration{phase:load}`를 사용한다.

각 부하 iteration은 HTTP 200, `success == true`, `chats` 배열, 요청한 20개 수, `hasNext == true`, 첫 Chat의 `chatId` 숫자와 `chatTitle` 문자열을 검사한다. 매 request에서 title 20개를 전부 재검증하지 않는다.

Metric 의미는 다음과 같다.

- `RATE`: offered load (초당 시작하도록 요청한 수)
- `http_reqs`: 성공 여부와 무관한 completed HTTP request rate
- `sre_successful_requests`: HTTP 200과 semantic check까지 성공한 successful throughput
- `sre_successful_request_duration`: semantic success 요청의 latency 분포
- `http_req_duration`: setup과 load의 HTTP latency 진단용 built-in metric

실패는 `sre_http_401`, `sre_http_403`, `sre_http_429`, `sre_http_other_4xx`, `sre_http_5xx`, `sre_timeout_errors`, `sre_transport_errors`, `sre_semantic_failures`, `sre_unexpected_http_status`로 구분한다. k6 v2.3.0 response의 `status`와 `error_code`를 이용하며 timeout code 1050을 timeout으로 센다. Error text/body는 출력하지 않는다. Timeout/4xx/5xx 세분화는 본 capacity 결과와 함께 확인한다.

초기 사용자 SLO는 다음과 같으며 실험 후 조정할 수 있다.

- Semantic success rate ≥99.9%
- semantic-success latency p95 <300ms, p99 <500ms
- HTTP timeout/failure rate <0.1%
- load generator가 정상인 상태에서 `dropped_iterations == 0`

k6 threshold는 load-phase check rate, `http_req_failed` rate, 성공 요청 latency p95/p99를 검사한다. Summary에는 p50/p95/p99/max를 둔다. `dropped_iterations > 0` 하나만으로 기계적으로 무효 처리하지 않는다. WSL CPU가 정상이고 VU가 충분히 사전 할당됐는데 SUT latency 증가와 함께 drop이 생기면 overload/FAIL evidence다. local generator가 sustained CPU 포화 또는 swap 상태에서 drop을 만든 경우에는 generator-limited run으로 INVALID 처리한다. 회선의 명백한 이상도 무효 사유다. WSL2 별도 terminal에서 `mpstat 1`을 관찰한다.

CPU throttling과 순간 Hikari pending은 병목 설명용 supporting signal이며 단독 hard failure threshold가 아니다. 지속적인 queue/backlog 증가로 steady-state가 지속 불가능하면 사후 FAIL 근거로 기록한다. 이 backlog 판단은 자동 metric threshold가 아니라 사람이 observability를 보는 판정이다.

Production 수동 중단 기준은 실제 사용자 영향, Pod restart/OOM, 지속적인 대규모 5xx, 수 초 이상 지속되는 p99, 예상하지 못한 cluster 불안정이다. k6 threshold는 최근 N초 sliding-window 보호 장치가 아니며 자동 abort로 간주하지 않는다. p99 500ms 위반만으로 자동 중단하지 않는다.

### Capacity smoke와 rate 탐색

#### Automated single run과 Prometheus 수집

먼저 1 req/s, 60초 smoke를 수행한다. Single runner는 B1 env 파일을 직접 읽고 production/JWT guard, Prometheus preflight, 새 결과 디렉터리 생성, mpstat, k6, Prometheus query_range 수집 순서로 실행한다. 기존 결과 디렉터리는 덮어쓰지 않는다.

~~~bash
python3 tests/sre/scripts/run-b1-capacity.py \
  --env-file tests/sre/env/.env.b1 \
  --rate 1 \
  --duration 60s \
  --run-id B1-20260926-smoke-r1
~~~

Prometheus URL 우선순위는 CLI의 --prometheus-url, process/env-file의 PROMETHEUS_URL, WSL default gateway다. 자동 탐지는 Linux ip route의 default gateway로 http://<gateway>:19090을 구성한다. Windows localhost를 WSL에서 가정하지 않고 Grafana API/proxy도 사용하지 않는다.

실험 전 /api/v1/status/buildinfo를 호출해 JSON status=success인지 확인한다. Prometheus URL 탐지나 preflight가 실패하면 기본적으로 load를 거부한다. 승인된 단일 비관측 smoke에서만 --allow-without-prometheus를 지정할 수 있다. 이 override로 실행해도 결과는 INVALID로 기록되고 non-zero 종료한다.

각 run은 tests/sre/results/<RUN_ID>/ 아래에 metadata.json, k6-summary.json, k6.log, mpstat.txt, prometheus-raw.json, metrics-summary.json을 저장한다. Prometheus raw artifact는 chat RPS, server p99, Backend CPU, CPU throttling, Hikari active/pending, 5xx rate selector의 query_range 응답을 포함한다. ACCESS_TOKEN과 Authorization header는 artifact에 쓰지 않으며 token은 k6 subprocess environment로만 전달한다.

기존 산출물만 다시 판정할 때는 offline rebuild를 사용한다. 이 명령은 저장된 `metadata.json`, `k6-summary.json`, `prometheus-raw.json`만 읽고 `metrics-summary.json`을 갱신한다. k6, API, Prometheus, auth refresh를 실행하지 않는다.

~~~bash
python3 tests/sre/scripts/rebuild-b1-summary.py \
  tests/sre/results/<RUN_ID>
~~~

여러 rate를 한 번씩 실행할 때는 bounded campaign runner를 사용한다. 아래 예시는 각 rate마다 별도 run을 만들고 60초 cool-down을 둔다.

~~~bash
python3 tests/sre/scripts/run-b1-campaign.py \
  --env-file tests/sre/env/.env.b1 \
  --rates 5,10,20,40,80 \
  --duration 180s \
  --cooldown 60 \
  --run-id-prefix B1-20260926-coarse
~~~

Campaign은 각 rate를 1회만 실행한다. Access token TTL은 30분이지만 campaign 전체 길이를 30분 이하로 제한하지 않는다. 각 k6 run 직전에 TTL을 확인하고, 필요하면 refresh token cookie를 회전한 뒤 state에 저장한다. 한 k6 run 안에서는 token을 바꾸지 않으므로 refresh 요청 latency는 capacity workload/SLO에 포함되지 않는다. INVALID, k6 non-zero exit/threshold failure, dropped_iterations > 0, client failure 중 하나면 이후 rate를 즉시 중단한다. Refresh 실패는 `INVALID`/`TOKEN_REFRESH_FAILED`, refresh 뒤 persistent state 저장 실패는 `INVALID`/`TOKEN_STATE_PERSIST_FAILED`로 기록하고 load를 시작하지 않는다. 이때 회전된 refresh token이 저장되지 않았다면 이전 token도 revoke됐을 수 있어 재사용할 수 없을 수 있다. FAIL rate 자동 반복은 하지 않는다. --allow-without-prometheus를 명시한 run도 INVALID가 되어 campaign이 중단된다.

이후 single run이나 campaign은 auth state의 최신 token chain을 자동 사용하므로 사람이 DevTools에서 token을 다시 복사할 필요가 없다. 정상 운용 중에는 refresh token이 14일 이상 사용되지 않아 만료되거나 서버에서 revoke된 경우에 OAuth 로그인 후 다시 bootstrap한다. State file을 분실·손상했거나 permission 검증에 실패한 경우에도 fail-closed 동작을 유지하고 재-bootstrap한다. Artifact metadata에는 `auth_source`, `token_refresh_attempted`, `token_refresh_succeeded`, `token_refresh_count`, `auth_state_updated`만 기록하며 credential 값은 저장하지 않는다.

아래 직접 k6 실행 예시는 runner를 사용하지 않는 저수준 대안이며 auth state/token 자동 갱신은 제공하지 않는다. token TTL이 전체 실행에 충분한 경우에만 사용한다.

먼저 `RATE=1`, `DURATION=60s` smoke를 수행한다. 아래 예시처럼 기존 결과 디렉터리가 있으면 중단하고, 매 실행마다 새 `RUN_ID`를 사용한다.

```bash
set -euo pipefail
set -a
source tests/sre/env/.env.b1
set +a

export RUN_ID="B1-20260926-r1"
RESULT_DIR="tests/sre/results/${RUN_ID}"
if [ -e "$RESULT_DIR" ]; then
  echo "result directory already exists: $RESULT_DIR" >&2
  exit 1
fi
mkdir -p "$RESULT_DIR"
RATE=1 DURATION=60s k6 run \
  --summary-export "$RESULT_DIR/summary.json" \
  tests/sre/k6/backend-capacity.js
```

smoke 확인 항목은 인증 성공, endpoint 정상 응답, B1 fixture preflight 통과, semantic check 성공, `dropped_iterations`, Grafana metric 유입, WSL generator CPU/swap이다. 결과 요약 파일뿐 아니라 metric tag의 `phase=load`를 확인한다.

Coarse 탐색 예시는 `5 → 10 → 20 → 40 → 80 → 160 req/s`다. 앞 단계에서 SLO 위반과 saturation이 뚜렷하면 다음 높은 부하까지 진행하지 않는다. 예를 들어 `40 PASS`, `80 FAIL`이면 `60`, 필요하면 `50` 또는 `70`으로 경계를 좁힌다. Warm-up은 필요할 때 별도 2분 수행하거나 첫 run을 결과에서 제외한다. steady-state는 3~5분, 동일 rate는 최소 3회 반복, run 사이는 최소 1분 cool-down 후 DB/service queue가 정상 상태로 돌아온 것을 확인한다. Production 반복 정책은 coarse 각 rate 1회, fine 각 rate 1회, 최종 최대 PASS 3회, 최초 FAIL 최대 2회다. 첫 FAIL에서 심각한 5xx, timeout 폭증, Pod restart 또는 사용자 영향이 있으면 재시도하지 않는다.

## Backend overload → recovery (B1 Recovery)

`backend-recovery.js`는 같은 authenticated Chat-list workload를 `normal_before → overload → normal_after` 순서의 constant-arrival-rate scenario 3개로 실행한다. 보통 `LOW_RATE ≈ 0.5 × C`, `HIGH_RATE ≈ 1.5~2.0 × C`에서 시작하되 실제 rate와 각 phase duration은 환경 변수로 명시한다. Scenario 이름 tag가 phase label이다.

Recovery에는 전체 run SLO threshold를 두지 않는다. HIGH phase는 의도적으로 overload한다. setup HTTP 요청은 `phase=setup`; 모든 workload request/custom SLO metric은 `phase=load`다. Raw JSON analyzer는 setup sample을 제외한다. Recovery에는 `sre_run_anchor` Counter가 setup 종료 직전에 기록된다. Analyzer는 그 raw JSON point를 run/scenario offset의 기준시각으로 사용하고, anchor가 없으면 분석을 거부한다. `--run-start-utc` fallback은 필요할 때 `--allow-legacy-run-start`를 명시해야 한다. 실제 smoke에서 raw JSON에 `sre_run_anchor` point가 있는지 반드시 확인한다.

LOW와 HIGH는 서로 다른 VU pool을 미리 확보한다. `LOW_PREALLOCATED_VUS`와 `HIGH_PREALLOCATED_VUS`의 기본 후보는 각각 `ceil(rate × HTTP_TIMEOUT_SECONDS × 약 1.2)`다. 이 값은 절대 throughput 공식이 아니므로 환경에서 조정한다. 각 scenario의 `maxVUs`는 해당 `preAllocatedVUs`와 같아 dynamic allocation을 기본으로 하지 않는다. `GRACEFUL_STOP` 기본값은 `HTTP_TIMEOUT + 5s`이고 override할 수 있다. JWT TTL에는 세 phase duration 합계, graceful stop, 두 setup request timeout, safety margin을 포함한다.

Analyzer에는 실제 `LOW_RATE`를 전달한다. 각 완전한 10초 recovery window는 모두 아래 기준을 만족해야 한다.

- `dropped_iterations == 0`
- completed count ≥ `0.9 × LOW_RATE × 10`
- semantic success rate ≥99.9%
- successful latency p95 <300ms 및 p99 <500ms
- error/timeout rate <0.1%

Recovery time은 `normal_after` 시작부터 위 기준을 만족하는 연속 3개 완전 window가 처음 확인될 때까지다. 완료 시각으로 bucket을 정하므로 overload에서 시작해 normal_after에 완료된 늦은 요청도 포함된다. partial final window는 판정에서 제외한다. HIGH phase drop은 자동 run failure가 아니라 phase별 관찰값으로 남긴다. Prometheus/Hikari/CPU/GC는 supporting signal이며 10초 recovery 판정의 hard gate가 아니다.

```bash
set -euo pipefail
set -a
source tests/sre/env/.env.b1
set +a

export RUN_ID="B1-RECOVERY-20260926-r1"
export LOW_RATE=20 HIGH_RATE=60
export LOW_DURATION=60s HIGH_DURATION=60s RECOVERY_DURATION=180s
RESULT_DIR="tests/sre/results/${RUN_ID}"
if [ -e "$RESULT_DIR" ]; then
  echo "result directory already exists: $RESULT_DIR" >&2
  exit 1
fi
mkdir -p "$RESULT_DIR"
k6 run --out "json=${RESULT_DIR}/raw.json" tests/sre/k6/backend-recovery.js

python3 - "$RESULT_DIR/raw.json" <<'PY'
import json, sys
found = any(
    (record := json.loads(line)).get("type") == "Point"
    and record.get("metric") == "sre_run_anchor"
    for line in open(sys.argv[1], encoding="utf-8")
    if line.strip()
)
if not found:
    raise SystemExit("raw JSON has no sre_run_anchor point")
print("sre_run_anchor present")
PY

python3 tests/sre/scripts/analyze-backend-recovery.py \
  --input "$RESULT_DIR/raw.json" \
  --low-rate "$LOW_RATE" \
  --low-duration "$LOW_DURATION" \
  --high-duration "$HIGH_DURATION" \
  --recovery-duration "$RECOVERY_DURATION" \
  --output "$RESULT_DIR/analysis.json"
```

## CNPG planned primary switchover under continuous writes

실험 이름은 **CNPG planned primary switchover under continuous writes**다. crash failover 실험으로 부르지 않는다. DB-SWITCH는 B1과 다른 OAuth 계정/token을 사용하고, `write-db-switchover.py run`은 시작 전에 그 계정의 Chat 목록을 한 번 읽어 `[SRE-B1-SEED]`가 있으면 거부한다.

Writer는 Python stdlib thread pool으로 예정 송신 slot을 open-loop dispatch한다. 기본 worker 수는 `ceil(WRITE_RATE × HTTP_TIMEOUT × 2)`이며 `MAX_IN_FLIGHT`로 조정할 수 있다(명시 override는 최소 `ceil(WRITE_RATE × HTTP_TIMEOUT)`). 이는 절대 throughput 공식이 아니다. 결과 요약에 계획 request count와 `max scheduling_delay_ms`가 나온다. 각 CSV row를 쓸 때마다 flush한다. `planned_request_count`와 `write_rate`를 각 row에 기록하고 reconciler는 sequence `1..N` 누락/중복을 검사한다. Request execution에서 발생하는 일반 Python `Exception`도 안전한 예외 type과 `CLIENT_EXCEPTION` row로 저장한다. `KeyboardInterrupt`/`SystemExit`는 삼키지 않는다.

`urllib` opener에는 retry handler가 없고 redirect도 거부한다. Retry는 하지 않는다. 각 request에 run ID, request ID, intended/actual send, completion, scheduling delay, HTTP status, latency, response Chat ID/title, Date header, error classification을 기록한다. Chat title marker는 `[SW:<compact-run-id>:<sequence>]` 형식이며, 예를 들면 `[SW:a7f3:000001]`이다. 코드가 50 code point 이내인지 검사한다. 2xx의 반환 title이 marker와 같아야 한다.

### DB-SWITCH 인증 (persistent auth state)

DB-SWITCH는 B1/E1과 같은 방식의 private auth state를 쓰되 파일은 따로다. 기본 경로는 `~/.local/state/saddallar-sre/dbswitch-auth.json`(디렉터리 `0700`, 파일 `0600`)이고 `--auth-state-file` 또는 `DBSWITCH_AUTH_STATE_FILE`로 바꿀 수 있다. B1의 `b1-auth.json` 경로는 거부하며 절대 읽거나 쓰지 않는다.

`run`과 `snapshot`은 시작 전에 필요한 TTL을 계산한다(`run`: `WRITE_DURATION + HTTP_TIMEOUT + TOKEN_SAFETY_MARGIN`, `snapshot`: `HTTP_TIMEOUT × 3 + 60s`). 부족하면 `POST /api/v1/auth/refresh` cookie 계약으로 갱신하고, refresh 전후 JWT subject가 같은지 확인한 뒤 회전된 refresh token과 함께 state에 atomic 저장한다. writer 실행 도중에는 refresh하지 않는다. Token 값은 출력하지 않으며 콘솔에는 `DB-SWITCH auth: source=... refreshed=...`만 남는다.

최초 한 번만 DB-SWITCH 전용 Google 계정으로 로그인해 access JWT와 `refreshToken` cookie 값을 `.env.dbswitch`의 `ACCESS_TOKEN`, `REFRESH_TOKEN`에 넣고 bootstrap한다(네트워크 호출 없음). 성공 뒤 두 값은 `.env.dbswitch`에서 지워도 된다. State가 이미 있으면 bootstrap은 아무것도 바꾸지 않는다. Refresh token이 만료(14일)되거나 revoke되면 다시 로그인해 state 파일을 지우고 bootstrap한다.

```bash
set -a; source tests/sre/env/.env.dbswitch; set +a
python3 tests/sre/scripts/write-db-switchover.py bootstrap
```

### Control run 먼저

전환 전 같은 account/rate/duration/writer의 control run을 실행한다. Control reconciliation이 `CONTROL_GATE_PASS`(결과 verdict `PASS`)이어야만 switchover를 진행한다. 다음 조건이 모두 필요하다: classification이 전부 `NORMAL`, request sequence 완전성, run/profile/mode metadata 일치, writer 최대 scheduling delay 기본 1000ms 이하, readback settling check 통과. anomaly가 있으면 `CONTROL_GATE_FAIL` 또는 `INVALID`이며 원인이 결과에 남는다.

```bash
set -euo pipefail
set -a
source tests/sre/env/.env.dbswitch
set +a

export RUN_ID="a7f3"  # 매 run마다 새 4~8자 소문자 영숫자 ID
RESULT_DIR="tests/sre/results/${RUN_ID}"
if [ -e "$RESULT_DIR" ]; then
  echo "result directory already exists: $RESULT_DIR" >&2
  exit 1
fi
mkdir -p "$RESULT_DIR"
python3 tests/sre/scripts/write-db-switchover.py run --mode control \
  --output "$RESULT_DIR/writer-control.csv"
sleep 60  # 최소 settling interval; 그 뒤 API readback을 수집한다.
python3 tests/sre/scripts/write-db-switchover.py snapshot --mode control \
  --output "$RESULT_DIR/readback-control.json"
python3 tests/sre/scripts/reconcile-db-switchover.py \
  --run-id "$RUN_ID" \
  --writer-csv "$RESULT_DIR/writer-control.csv" \
  --readback-json "$RESULT_DIR/readback-control.json" \
  --output "$RESULT_DIR/control-reconciliation.json"
```

Control 결과에 `CONTROL_GATE_FAIL` 또는 `INVALID`가 있으면 planned switchover를 진행하지 않는다. Control 결과의 `control_latency_p99_ms` 값을 확인해 별도 변수 `CONTROL_P99_MS`에 기록한다.

### Planned switchover run과 operator flow

Switchover run에는 새 compact `RUN_ID`를 쓴다. Token은 auth state에서 자동으로 갱신된다. GitLab pipeline 생성, runner 대기, preflight 시간을 감안해 `WRITE_DURATION=8m` 정도로 잡고, writer 시작 약 60초 뒤에 전환 job을 실행한다. Writer를 시작한 뒤 운영자는 기존 operator 경로를 사용한다. Repository에서 확인한 경로는 GitLab **Dev branch의 web pipeline**에서 `OPS_TASK=cnpg-switchover`를 지정해 pipeline을 실행하고, 생성된 manual `cnpg-switchover` job을 누르는 것이다. Job은 `k3s/database/cloudnative-pg/scripts/ops-cnpg-switchover.sh`를 실행하며 preflight, `kubectl cnpg promote`, 새 primary 확인과 기존 연속 verifier를 수행한다. 로컬 terminal에서 ops script를 직접 실행하지 않는다. 이 harness는 switchover를 실행하지 않는다.

기록할 timeline은 서로 다른 의미를 가진다.

- `T_click`: 사람이 GitLab에서 pipeline/job을 trigger한 시각
- `T_job`: runner job 시작 시각
- `T_promote`: CI log의 실제 switchover/promote section 시각
- `T_primary`: CNPG currentPrimary 변경을 확인한 시각
- `T_recover`: 코드가 안정 request 구간으로 계산한 write-path recovery 시각

RTO-like 관찰값은 `T_click`이 아니라 `T_promote → T_recover`를 기준으로 한다. `T_primary`는 observer가 변경을 확인한 timestamp로 적는다.

```bash
set -euo pipefail
set -a
source tests/sre/env/.env.dbswitch
set +a

export RUN_ID="b8c4"  # control ID와 다른 새 ID
export WRITE_DURATION=8m
RESULT_DIR="tests/sre/results/${RUN_ID}"
if [ -e "$RESULT_DIR" ]; then
  echo "result directory already exists: $RESULT_DIR" >&2
  exit 1
fi
mkdir -p "$RESULT_DIR"
# While this command runs, start the GitLab Dev web pipeline from another terminal/browser and record T_*.
python3 tests/sre/scripts/write-db-switchover.py run --mode switchover \
  --output "$RESULT_DIR/writer-switchover.csv"
sleep 60
python3 tests/sre/scripts/write-db-switchover.py snapshot --mode switchover \
  --output "$RESULT_DIR/readback-switchover.json"
export T_PROMOTE_UTC="2026-09-27T12:00:00+09:00"  # CI log의 promote section 시각으로 교체
export CONTROL_P99_MS="100"                       # passing control artifact 값으로 교체
python3 tests/sre/scripts/reconcile-db-switchover.py \
  --run-id "$RUN_ID" \
  --writer-csv "$RESULT_DIR/writer-switchover.csv" \
  --readback-json "$RESULT_DIR/readback-switchover.json" \
  --promote-utc "$T_PROMOTE_UTC" \
  --control-p99-ms "$CONTROL_P99_MS" \
  --output "$RESULT_DIR/switchover-reconciliation.json"
```

Writer 종료 후 기본 최소 settling time은 60초다. 그 뒤 authenticated application API readback snapshot을 만든다. Snapshot에는 `captured_at_utc`, `run_id`, `system_profile`, `mode`가 들어간다. Reconciler는 capture가 마지막 client completion 이후 60초 이상인지 검사하며 짧으면 fail-closed `INVALID`다. 필요 시 `--settling-seconds`를 명시적으로 조정한다. CLI는 readback API 조회를 직접 하지 않는다.

Reconciliation은 writer CSV와 API snapshot만 비교한다. 표현은 **전환 후 application read path를 통한 write persistence/readback reconciliation**이다. PostgreSQL physical row를 직접 검증하는 방식은 아니다. `chatId`는 응답을 받은 2xx의 primary reconciliation key이고, 응답을 받지 못한 요청은 run marker로 찾는다. PostgreSQL sequence/chatId gap만으로 loss를 판단하지 않는다. Current run prefix만 비교해 이전 실험 marker가 orphan이 되지 않게 한다.

Classification과 verdict:

- `NORMAL`: 2xx, 반환 `chatId`/title 일치, readback에 같은 chatId/title 존재
- `ACKNOWLEDGED_WRITE_LOSS`: 2xx였지만 readback에 해당 chatId 없음
- `AMBIGUOUS_COMMITTED`: timeout/network 결과지만 readback marker 존재
- `ERROR_RESPONSE_BUT_COMMITTED`: 5xx 응답이지만 readback marker 존재
- `FAILED`: timeout/5xx이고 readback marker 없음
- `DUPLICATE`: 같은 marker가 두 개 이상 존재
- `RESPONSE_MISMATCH`: 2xx response의 chatId/title 불일치
- `OTHER_4XX`: 400/404/409 등 client/contract 오류 후보
- `AUTH_INVALID`: 401/403, run 무효
- `CLIENT_EXCEPTION`: HTTP library/Python 실행 예외, harness 무효 후보
- `ORPHAN_ROW`: 이번 run prefix Chat이 readback에 있으나 writer record가 없음

Switchover verdict는 `PASS`(모든 expected request가 NORMAL, anomaly 0), `DEGRADED`(correctness loss 없이 ambiguous/5xx committed/failed availability anomaly), `CORRECTNESS_FAIL`(acknowledged loss/duplicate/response mismatch), `INVALID`(auth/client/artifact/sequence/profile/mode/settling 문제)로 나뉜다. Control은 anomaly가 하나라도 있으면 PASS가 아니라 `CONTROL_GATE_FAIL` 또는 `INVALID`다. Counts는 결과 JSON에 모두 유지된다.

`T_recover`는 `--promote-utc`부터 계산한다. Promote 전에 보낸 요청은 promote 뒤 완료되어도 recovery evidence에서 제외한다. 현재 `WRITE_RATE`에서 `K=ceil(WRITE_RATE × 10)`개의 연속 post-promote 요청을 사용한다. 모든 요청이 NORMAL이고 client error가 없어야 하며 latency가 `max(1000ms, control p99 × 2)` 이하여야 한다. 이 control-relative threshold는 write path recovery용 실험 기준이며 제품 SLO가 아니다. 조건을 만족하는 첫 안정 구간의 첫 `actual_send_ts`가 `T_recover`다. 그 뒤 anomaly가 발생하면 recovery state를 `RELAPSE`로 따로 표시한다. 결과는 write availability/error interval과 persistence reconciliation count를 분리한다. 이를 RTO 보장으로 표현하지 않는다.

## E1 통합 AI 파이프라인 (closed-loop concurrency)

`run-e1-integrated.py`는 `Backend → Outbox/Kafka → agent-worker → LLM mock → MCP mock → ai.chat.events → Backend → Redis/SSE` 전체 경로를 동시 진행 AI Job 수(concurrency) 기준으로 측정한다. RPS가 아니라 concurrency 단계(`3,6,12,24,48`)를 올린다. Backend는 chat당 active AI job을 하나만 허용하므로, job마다 새 Chat을 만들어 `CHAT_AI_JOB_IN_PROGRESS` 거절이 섞이지 않게 한다.

전제: `k3s/test-support/llm-mock`이 떠 있고 Agent `GMS_BASE_URL`이 mock을 가리키며 MCP는 `MCP_MODE=mock`이다. 기본 workload는 현재 LLM mock 계약(`RouteDecision` + `StockAnalysisIntent`)에 맞춘 `삼성전자 현재가 알려줘` 하나다. Order/Portfolio E2E 결과로 해석하지 않는다.

인증은 B1 runner와 같은 private auth state(`~/.local/state/saddallar-sre/b1-auth.json`)를 재사용하므로 `.env.e1`에 token을 다시 넣지 않는다. 실행 중 같은 계정으로 프론트 SSE를 열어 두지 않는다.

```bash
cp tests/sre/env/.env.e1.example tests/sre/env/.env.e1   # BASE_URL, SRE_ALLOW_PROD, EXPECTED_HOST, SRE_TEST_USER_EMAIL

# smoke
python3 tests/sre/scripts/run-e1-integrated.py \
  --env-file tests/sre/env/.env.e1 --levels 3 --jobs-per-level 6 \
  --job-timeout 30 --run-id E1-20260927-smoke

# campaign (첫 FAIL 단계에서 멈춤; 더 보려면 --continue-on-fail)
python3 tests/sre/scripts/run-e1-integrated.py \
  --env-file tests/sre/env/.env.e1 --levels 3,6,12,24,48 --jobs-per-level 60 \
  --job-timeout 30 --cooldown 5 --run-id E1-20260927-stock-mock-r1
```

단계별 job 수는 `max(--jobs-per-level, --jobs-factor × concurrency)`다(기본 factor 10, c48이면 480). 부하가 끝나면 accept됐지만 끝나지 않은 job을 `--drain-timeout`(기본 60초)까지 기다려 backlog가 다음 단계로 넘어가지 않게 한다. SSE emitter와 access token이 30분이므로 `--max-campaign-minutes`(기본 25분)를 넘기면 다음 단계를 시작하지 않는다. SSE 연결이 끊기면 캠페인을 멈춘다. 단계 중 오류나 Ctrl-C에도 생성한 Chat은 `finally`에서 soft delete한다.

결과는 `tests/sre/results/<RUN_ID>/`의 `campaign-summary.json`, `sse-events.jsonl`, 단계별 `c<N>/jobs.csv`, `metrics-summary.json`, `metadata.json`이다.

- `acceptance_latency`: message POST → Backend 202
- `e2e_latency`: POST 시작 → `AI_JOB_COMPLETED` SSE 수신 (timeout 전에 끝난 job만)
- `queue_wait_latency`: POST 시작 → `AI_JOB_STARTED` SSE 수신. Backend, outbox relay, Kafka 대기
- `processing_latency`: `AI_JOB_STARTED` → terminal SSE 수신. worker, LLM mock, MCP mock 처리
- `late_terminal`, `pending_after_drain`: timeout 뒤에 끝난 job, drain 후에도 안 끝난 job(`DRAIN_INCOMPLETE`)
- `observed_completion_throughput_jobs_per_s`: 성공 job / (첫 POST → 마지막 terminal)
- `post_accept_drain_ms`: 마지막 202 → 마지막 terminal event. Kafka consumer lag 회복 시간이 아니다. lag는 `ai-chat-workers` group을 broker tooling으로 따로 수집한다.

해석 주의:
- Backend AI outbox relay는 기본 `batch-size=1`, `poll-delay=500ms`라 Backend Pod당 Kafka 유입이 약 2 jobs/s로 제한된다. concurrency를 올릴 때 `queue_wait`만 커지고 `processing`이 그대로면 병목은 worker가 아니라 outbox/Kafka 쪽이다. 반대로 `processing`이 커지면 worker(또는 LLM/MCP) 쪽이다. 두 값 모두 이벤트가 SSE로 돌아오는 경로 지연을 포함한다.
- 이 harness는 B1 계정을 쓴다. 단계가 끝나면 생성 Chat을 soft delete하지만 중단되면 남을 수 있으므로, 이후 B1 전에 fixture를 다시 확인한다.

## B2 같은 Chat 동시 요청 정합성

`run-b2-same-chat.py`는 Backend Pod가 여러 개일 때 chat당 active AI job 가드(`Chat` 행 `FOR UPDATE` + active job partial unique index)가 지켜지는지 확인한다. 라운드마다 새 Chat 하나를 만들고 N개의 `POST /messages`를 barrier로 동시에 보낸다. E1과 같은 계정, auth state, SSE 설정(`.env.e1`)을 쓴다.

라운드 PASS 조건은 다음과 같다. 정확히 202 1건과 `409 CHAT_AI_JOB_IN_PROGRESS` N-1건, 그 외 status 0건. `AI_JOB_COMPLETED`까지 도달. 완료 뒤 follow-up 메시지 1건이 다시 202(가드 해제). 전체 AI job 2개, 완료 이벤트 2개, USER 메시지 2개(수락된 내용만), ASSISTANT 메시지 2개.

```bash
python3 tests/sre/scripts/run-b2-same-chat.py --env-file tests/sre/env/.env.e1 \
  --levels 2,5,10,20 --rounds 10 --run-id B2-20260927-r1
```

결과는 `tests/sre/results/<RUN_ID>/`의 `summary.json`, `rounds.csv`, `sse-events.jsonl`이다. `GUARD_VIOLATION`(202가 2건 이상이거나 job 중복)과 `MESSAGE_MISMATCH`(거절된 요청의 메시지가 저장됨)는 correctness 위반이며 `status=CORRECTNESS_FAIL`이다. `UNEXPECTED_STATUS`(5xx, timeout, 다른 4xx), `TERMINAL_MISSING`, `AI_FAILED`, `RELEASE_FAIL`은 가용성/harness 실패로 따로 센다. `burst_request_latency`는 락 대기로 409 응답이 얼마나 늦어지는지 보는 지표다.

동시 요청이 도착하는 시간 퍼짐(`burst_spread_ms`, 네트워크 꼬리로 최대 약 1.1초)보다 첫 job이 먼저 끝나면, 늦게 온 요청은 가드가 풀린 뒤 정상 수락된다. harness는 두 번째 202를 첫 job의 terminal event 관측 뒤에 받았으면 `SEQUENTIAL_REACCEPT`로 분류하고 correctness 위반으로 세지 않는다(SSE 전달 지연만큼은 보수적으로 위반 쪽으로 판정). 첫 job이 burst보다 오래 살아야 라운드가 실제로 동시성을 검증하므로(`condition_met`), 그렇지 않은 라운드가 있거나 `SEQUENTIAL_REACCEPT`가 있으면 전체 status는 `PASS`가 아니라 `INCONCLUSIVE`다. 이때는 LLM mock에 `LLM_MOCK_DELAY_MS=1500` 정도를 주고 다시 실행한다. 같은 chat은 같은 partition/worker로 가므로 SSE 순서만으로는 실제 이중 active job을 판별할 수 없다. 최종 판정이 필요하면 `ai_jobs`의 `created_at`/`finished_at` 구간 겹침을 DB에서 확인한다.

클라이언트는 요청이 어느 Backend Pod로 갔는지 알 수 없다. 여러 Pod에 분산됐는지는 실행 후 각 Backend Pod 로그의 `/api/v1/chats/<chatId>/messages` 요청 수로 확인한다.

## Agent Worker 장애: consumer rebalance와 무손실 복구

E1 지속 부하 중 `ai.chat.request` partition 하나를 소유한 agent-worker Pod를 죽이고, rebalance, lag 증가와 해소, E2E 영향, job 유실/중복을 측정한다. 핵심 invariant는 "수락된 AI job은 worker 장애에도 최종적으로 정확히 한 번의 정상 completion으로 수렴한다"이다. Kafka는 at-least-once라 재전달·재실행(`executions > 1`)은 허용하고 보고만 하며, 사용자 결과(assistant 메시지 1개, job 1개, COMPLETED)가 한 번인지로 판정한다.

- 장애 방식: `kill-agent-worker.sh`가 해당 partition 소유 Pod를 `--grace-period=1`로 삭제한다(SIGTERM 후 1초 뒤 SIGKILL). worker는 PID 1이라 컨테이너 안 `kill -9 1`은 무시된다. `GRACE=30`은 rollout 같은 정상 종료 비교용이다.
- 처리 중 job이 있어야 재전달 경로를 검증하므로 LLM mock에 `LLM_MOCK_DELAY_MS=1500`을 준다(job 약 3초, 3 worker 처리량 약 0.9 jobs/s). 부하는 포화가 아닌 c3 정도로 둔다.
- SSE에는 terminal guard에 걸린 중복 completion 알림이 나가지 않으므로 중복/유실 판정은 DB(`query-worker-failover-db.sh`)로 한다.

```bash
# CP: mock delay
kubectl -n saddallar set env deploy/llm-mock LLM_MOCK_DELAY_MS=1500

# Kafka 클러스터 host: lag 기록 (끝나면 Ctrl-C → 요약 출력)
bash tests/sre/scripts/poll-kafka-lag.sh lag-wkill-r1.csv

# WSL: E1 지속 부하 (약 5분)
python3 tests/sre/scripts/run-e1-integrated.py --env-file tests/sre/env/.env.e1 \
  --levels 3 --jobs-per-level 240 --jobs-factor 0 --job-timeout 90 --drain-timeout 120 \
  --run-id E1-20260927-wkill-r1

# CP: 부하 시작 약 2분 뒤 P0 소유 worker kill → timeline JSON
PARTITION=0 GRACE=1 bash tests/sre/scripts/kill-agent-worker.sh > wkill-r1-timeline.json

# CP: E1 종료 후 DB invariant 확인
bash tests/sre/scripts/query-worker-failover-db.sh E1-20260927-wkill-r1

# WSL: timeline JSON을 results에 옮긴 뒤 전/중/후와 recovery 계산
python3 tests/sre/scripts/analyze-worker-failover.py \
  --jobs-csv tests/sre/results/E1-20260927-wkill-r1/c3/jobs.csv \
  --timeline-json tests/sre/results/E1-20260927-wkill-r1/timeline.json \
  --output tests/sre/results/E1-20260927-wkill-r1/failover-analysis.json
```

PASS 조건: DB summary의 `not_completed`, `assistant_message_violations`, `job_count_violations`가 모두 0이고 E1 결과에 `never_terminal`(유실)이 0. `re_executed`와 `multiple_completed_events`는 재전달이 실제로 일어났다는 관찰값이다. Recovery는 kill 뒤 E2E p95가 kill 전 p95의 1.5배 이내이고 처리량이 kill 전의 80% 이상인 10초 window가 3개 연속으로 이어지기 시작한 시각이다. 부하가 끝난 뒤의 drain 구간은 판정에서 제외한다.

## Backend Pod 장애: 지속 HTTP 트래픽의 routing과 recovery

B1 부하 중 Backend Pod를 종료해 사용자 요청이 남은 Pod로 무중단 전환되는지 본다. 판정은 오류 건수·오류 구간·p99와, EndpointSlice에서 Pod가 빠지고 다시 채워지는 시각이다. 부하는 Pod 하나가 빠져도 남은 Pod가 여유 있게 감당하는 200 RPS를 기본으로 하여 "장애 오류"와 "용량 부족"을 섞지 않는다.

- `MODE=delete`: 일반 삭제(grace 45s = preStop 5s + Spring Boot graceful shutdown)
- `MODE=force`: grace 1초. 프로세스 강제 종료에 가까운 경우
- `MODE=rollout`: `kubectl rollout restart deploy/backend`. 실제 배포와 같은 순차 교체

```bash
# WSL: 요청 단위 raw를 남기며 부하 (delete/force 4분, rollout 6분)
python3 tests/sre/scripts/run-b1-capacity.py --env-file tests/sre/env/.env.b1 \
  --rate 200 --duration 4m --run-id B1-20260927-bkill-d1 --raw-output

# CP: 부하 시작 약 60초 뒤
MODE=delete bash tests/sre/scripts/kill-backend-pod.sh > d1-timeline.json

# WSL: timeline JSON을 results에 저장한 뒤
python3 tests/sre/scripts/analyze-backend-failover.py \
  --raw tests/sre/results/B1-20260927-bkill-d1/k6-raw.jsonl \
  --timeline-json tests/sre/results/B1-20260927-bkill-d1/timeline.json \
  --output tests/sre/results/B1-20260927-bkill-d1/failover-analysis.json
```

`kill-backend-pod.sh`는 0.5초마다 Service EndpointSlice의 ready Pod와 Backend Pod 상태 변화를 기록하고, 교체가 끝나(ready endpoint 수 = replicas, 종료 중/미Ready Pod 없음, 대상 또는 초기 Pod가 모두 빠짐) 15초가 지나면 timeline JSON을 출력한다. 분석기는 load 요청을 완료 초 단위로 묶어 status(0 = transport, error_code 1050 = timeout)별 오류와 p99를 계산하고, 마지막 오류 이후 5초 연속 오류 0이고 p99가 max(500ms, 사전 p99 × 1.5) 이내가 되는 시각을 recovery로 본다. raw 파일은 크므로(200 RPS × 6분 ≈ 수십 MB) results 아래에만 둔다.

## Production 관찰과 run 무효 조건

모든 production run에서 별도 B1/DB-SWITCH identity, token TTL, fixture/account, profile, baseline 상태를 확인한다. P0에는 자동 environment snapshot이나 자동 abort가 없다. 수동 abort 기준은 실제 사용자 영향, Pod restart/OOM, 지속적인 대규모 5xx, p99 수 초 지속, 예상하지 못한 cluster 불안정이다. Capacity SLO p99 500ms 초과 하나만으로 자동 abort하지 않는다.

B1 capacity에서 local generator 포화/swap/회선 이상은 run 무효 사유다. Generator가 정상인 상태에서 dropped iteration이 SUT saturation과 함께 발생하면 overload evidence다. Recovery HIGH phase drop은 관찰값이다. 모든 run의 401/403 또는 만료 token은 authentication-invalid다. DB-SWITCH control 결과가 gate를 통과하기 전에는 GitLab switchover job을 시작하지 않는다.

## 미구현 P1/P2 TODO

- P1: runbook/identity 준비 절차 polish
- P2: environment snapshot 자동화, observability PromQL catalog, automated abort guard, low-cost/HA 비교 문서 polish
- AI Worker capacity는 조건부 후속 범위

실험 ID 예시: `B1-20260926-r1`, `B1-RECOVERY-20260926-r1`, `DB-SWITCH-20260927-r1`, `E1-20260927-stock-mock-r1`.
