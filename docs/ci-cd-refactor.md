# CI/CD 구조 개선 (Phase별 진행 기록)

이 문서는 GitLab monorepo CI/CD 구조 개선의 공통 컨텍스트와 Phase별 결과를 기록한다.
각 Phase는 별도로 진행하며, 한 Phase에서 다른 Phase 작업을 미리 하지 않는다.

## 현재 구조

- 루트 `.gitlab-ci.yml` (stages: test → build → migrate → deploy)와 `.gitlab/*.yml` include:
  `common.yml`, `database.yml`(Flyway), `cnpg.yml`, `runtime.yml`(redis/runtime), `backend.yml`,
  `kafka.yml`, `agent-server.yml`, `mcp-server.yml`
- 매니페스트: `k3s/` (backend, agent-server, mcp-server, redis, database/flyway,
  database/cloudnative-pg, infra/kafka, runtime)
- 클러스터 2개 (VPC 다름)
  - CI/infra cluster: GitLab Runner, BuildKit, Kafka, 일부 observability.
    Kafka는 `k3s-cd` runner Pod의 in-cluster ServiceAccount로 배포한다
    (`deploy-kafka.sh`가 임시 kubeconfig를 직접 생성).
  - Runtime k3s (cp + app-01~03): Backend, Agent/MCP, Redis, CNPG(PostgreSQL 16).
    GitLab Agent context `s15-fintech-finance-sub1/S15P21D103:runtime-dev`로 배포(`.k8s-deploy`).
- 배포 브랜치: `Dev`. 배포 정책은 job마다 고정(Phase 7): backend/agent/mcp 자동(`DEPLOY_FREEZE=true`면 manual), redis·cnpg·kafka·database-migrate 항상 manual.
- Git이 desired state의 source of truth다. live cluster를 `kubectl edit/patch`로 바꾸지 않는다.
- CNPG profile(single/ha-async/ha-sync)은
  `k3s/database/cloudnative-pg/environments/dev/kustomization.yaml`, 앱 profile(low-cost/ha)은
  `k3s/ACTIVE_PROFILE`이 가리킨다.
- CNPG deploy와 Flyway migrate는 `resource_group`으로 직렬화되어 있다.

## 목표 구조

- 단일 pipeline 유지 (parent/child, dynamic child, `include:rules`로 파일 숨기기 도입 안 함).
- component마다 경로를 `src` / `state` / `ci-own`으로 나누고, 공유 CI 파일
  (`.gitlab-ci.yml`, `.gitlab/common.yml`)은 `ci-shared`.
  - validate(읽기 전용) trigger = src ∪ state ∪ ci-own ∪ ci-shared
  - build trigger = src ∪ ci-own (이미지 component는 현재 src ∪ state ∪ ci-own: Phase 3 D2)
  - deploy(mutation) trigger = src ∪ state ∪ ci-own (ci-shared 제외)
- `changes` 기반 rule은 반드시 pipeline source 조건과 함께 쓴다
  (web/schedule pipeline에서 `rules:changes`는 항상 true).
- 모든 deploy job에 `environment:` 부여 (배포 이력 + "Prevent outdated deployment jobs").
- `resource_group`: `saddallar-db-migration`(cnpg-deploy, cnpg-verify, database-migrate, db-schema-check, Phase 6 DB ops job) /
  `runtime-deploy`(backend, redis, agent, mcp) / `infra-kafka-deploy`(kafka).
  이름은 바꾸지 않는다(Phase 2 결정: 이름 변경 중에는 옛 이름과 새 이름의 job이 서로 배제되지 않는 위험이 이득보다 큼).
- 배포 정책: CNPG·Kafka·Flyway migrate·Redis = 항상 manual, Backend·Agent·MCP = auto
  (Phase 7에서 전환 완료).
- 부하 테스트/HA 실험/reconcile은 web에서만 뜨는 별도 ops pipeline 흐름으로 분리.

## 판단 기준 (충돌 시 위쪽 우선)

1. stateful infra 변경 안전성
2. unrelated deploy 방지
3. blast radius 최소화
4. Git이 source of truth
5. 장애 시 어떤 job이 무엇을 바꿨는지 추적 가능
6. 이해하기 쉬운 pipeline
7. 학생 팀 규모에 과하지 않을 것

## Phase 0: 보안 위생 (완료)

### Secret 추적 점검

- `k3s/**/env/*.secret.env`는 Git에 추적되지 않는다. 추적되는 것은 `*.secret.env.example`뿐이다.
- 로컬 ref와 fetch된 remote ref 전체 이력에서 `*.secret.env`가 커밋된 적이 없다.
  (fetch하지 않은 remote 브랜치는 점검 범위 밖이다.)
- `.gitignore`의 env negation 규칙들 뒤에 `*.secret.env`를 명시적으로 추가했다.
  나중에 넓은 `!*.env` 예외가 생겨도 secret 파일은 계속 무시된다.
- `__pycache__/`는 루트 `.gitignore`가 레포 전체에서 무시하며, 추적 이력도 없다.

### Kafka 배포 권한 분리

`k3s-cd` runner는 runtime 배포(`.k8s-deploy`)도 실행하므로, runner 전체의 기본
ServiceAccount에 Kafka 권한을 주지 않는다. `kafka-deploy` job만 전용 SA로 바꿔서 실행한다.

- `k3s/infra/kafka/bootstrap/serviceaccount.yaml`: `gitlab-cd/kafka-deployer`
- `rolebinding.yaml`: subject를 `kafka-deployer`로 바꿈. 전환 기간에는 `default`도 함께 둔다.
- `.gitlab/kafka.yml`: `kafka-deploy`에 `KUBERNETES_SERVICE_ACCOUNT_OVERWRITE: kafka-deployer`
- runner 설정 (레포 밖, Helm values): `[runners.kubernetes]`의
  `service_account_overwrite_allowed = "^kafka-deployer$"`. `service_account`는 바꾸지 않는다.
- `deploy-kafka.sh`: `kubectl auth whoami`가 `system:serviceaccount:gitlab-cd:kafka-deployer`가
  아니면 mutation 전에 실패한다 (fail-closed).

전환 순서:

1. C1 merge 후 운영자가 `kubectl apply -k k3s/infra/kafka/bootstrap`을 실행한다
   (SA 생성, subject 두 개가 됨. 기존 job은 계속 동작).
2. `k3s-cd` runner Helm values에 overwrite 허용 정규식을 추가하고 `helm upgrade`한다.
3. C2 merge 후 manual `kafka-deploy`를 1회 실행해 whoami preflight 통과를 확인한다.
4. 후속 작업 (아래)

### 후속 작업 (Phase 0 잔여, C2 검증 후 별도 진행)

- RoleBinding에서 `gitlab-cd/default` subject를 제거하고 bootstrap을 다시 apply한다.
- `validate-kafka-render.sh`의 subject 검사를 "`default` 없음"으로 강화한다.
- 확인: `kubectl auth can-i patch statefulsets.apps -n kafka --as=system:serviceaccount:gitlab-cd:default`
  → `no`.

### GitLab UI에서 할 일

- `k3s-cd` runner를 protected로 설정한다. `k3s-ci`는 MR validate가 돌아야 하므로 바꾸지 않는다.
- `Dev` 브랜치가 protected인지, push/merge 권한이 누구에게 있는지 확인한다.

## Phase 2.5: CNPG deploy 성공 조건을 runtime 기준으로 강화 (완료)

배경: [2026-09-24 사고](incidents/2026-09-24-cnpg-ha-sync-not-reloaded.md). ha-sync 전환은 CI상 성공이었지만 PostgreSQL은 async였다.

### 결정 사항

| # | 결정 |
| --- | --- |
| D1 | DB 접근은 일회성 검증 Job → `saddallar-db-rw`. `pods/exec`는 쓰지 않는다. |
| D2 | 모니터링 계정은 `pg_monitor`만 가진다. `pg_file_settings`는 읽을 수 없으므로 파일/runtime 비교는 구현하지 않는다. 대신 ha-sync에서 `pg_settings.source = 'default'`이면 FAIL로 한다. |
| D3 | 쓰기 probe는 구현하지 않는다(근거는 사고 기록). |
| D4 | verifier의 read-only 성질은 kubectl 동사 허용 목록 + 계약 테스트로 강제한다. |
| D5 | `cnpg-verify`는 Dev의 web pipeline에서 `OPS_TASK == "cnpg-verify"`일 때만 생성되고, manual, `allow_failure: false`다. |

### 역할 분담: 동시 변경 방지

- MR 단계: Phase 5의 infra 격리 검사가 CNPG와 Flyway 동시 변경을 먼저 막는다.
- Dev push 단계: `db-change-guard`가 한 번 더 막는다. 실패하면 `cnpg-deploy`와 `database-migrate`가 실행되지 않는다.

### 알려진 한계와 후속 작업

- **Phase 2 후속 (`access_as: ci_job`)**: agent `runtime-dev`가 `ci_access`만 쓰고 있어 모든 deploy job이 agentk ServiceAccount 권한으로 실행된다. "verifier는 mutation 권한이 없다"를 Kubernetes RBAC로 강제하려면 `access_as: {ci_job: {}}` impersonation과 environment별 RoleBinding이 필요하다. Phase 2에서 설계만 했다: [docs/design/agent-access-as.md](design/agent-access-as.md).
- ~~Phase 1 전 web pipeline~~ (Phase 1에서 해소): `OPS_TASK=cnpg-verify` web pipeline에는 `cnpg-verify`만 생성된다. DB mutation job은 Dev push에서만 생성되므로 `db-change-guard`의 web/schedule 한계도 더 이상 해당하지 않는다.
- **긴급 강등 경로 (Phase 2.5 후속 B)**: ha-sync → ha-async 전환만 HA node 수/hostname preflight를 면제한다(`cnpg_profiles.is_sync_demotion`, primary Running/Ready는 필수). 사후 gate는 완화하지 않는다. node가 죽은 상태에서는 job이 실패로 끝나고, RESULT의 `replication_mode`로 sync 해제 반영 여부를 판단한다([runbook](runbooks/cnpg-deploy-failure.md) 6절).
- **후속 작업: primary node 장애 break-glass 미정**: primary가 있던 node가 죽어 Ready primary가 없으면 강등 경로도 거부된다(failover quorum이 promotion을 막을 수 있음). 누가 어떤 수단으로 조치하고 사후에 Git을 어떻게 맞출지 팀이 정해야 한다. 정해지기 전에는 node 복구를 우선한다.
- **검증 Job TLS**: `sslmode=require`로 암호화는 하지만 서버 인증서는 검증하지 않는다. `verify-full`(CNPG CA 마운트)은 후속 검토 대상이다.
- **Job timeout 예산 (Phase 2.5 후속 A)**: 실제 적용 timeout은 `CI_JOB_TIMEOUT`이다. gitlab-runner가 job payload의 `RunnerInfo.Timeout`으로 채우며, Pod `activeDeadlineSeconds`와 같은 값이다. `timeout: 45m` 키워드는 요청값일 뿐이다. `deploy-cnpg.sh`는 apply 전에 최악의 경우 필요한 시간을 남은 timeout과 비교한다. instance 수가 바뀌는 전환에는 약 35분이 필요하므로 프로젝트 Timeout(1h로 변경함)과 runner Maximum job timeout을 40분 이상으로 둔다. `cnpg-verify`와 `database-migrate` preflight는 한 회차가 최대 약 3분이라 예산 검사를 두지 않는다.
- **root cause 미확정**: reload 누락의 원인은 operator 버전과 instance-manager 로그로 추가 조사가 필요하다.

## Phase 1: workflow:rules 정리와 MR 검증 활성화 (완료)

### pipeline 종류

| pipeline | 조건 (`workflow:rules`) | 생성되는 job |
| --- | --- | --- |
| MR → Dev | `merge_request_event` + target `Dev` | 변경 경로에 해당하는 validate/test만 (backend/agent/mcp-test, database-verify, cnpg/kafka-validate) |
| Dev push | `Dev` + `push` | validate/test, build, guard, migrate/deploy(manual) |
| Dev web, config-only | `RUNTIME_CONFIG_ONLY=true` | runtime-validate, backend-config-deploy, (`REDIS_CONFIG_ONLY=true`이면) redis-deploy |
| Dev web/schedule, ops | 알려진 `OPS_TASK`만 (Phase 6 표 참고) | 해당 ops job만 |
| 그 외 | feature branch push, 변수 없는 web, 알 수 없는 `OPS_TASK`, ops와 config-only 동시 지정, Dev 외 브랜치로 가는 MR | pipeline 없음 |

- 모든 `rules:changes`는 `$CI_PIPELINE_SOURCE == "push"`(Dev) 또는 `merge_request_event`(target Dev)와 함께 쓴다. web/schedule에서는 changes가 항상 true이므로 changes 기반 job이 생성되지 않는다.
- build/migrate/deploy job은 MR pipeline에서 생성되지 않는다(계약 테스트로 강제).
- `$CI_OPEN_MERGE_REQUESTS` 규칙은 두지 않는다. feature branch push는 pipeline을 만들지 않으므로 중복이 없고, 이 규칙은 Dev에서 열린 MR이 있을 때 Dev push pipeline(배포)을 막는다.
- 쓰이지 않던 `.runtime-deploy-rules` 템플릿을 삭제했다.

### 검증 방법

- `k3s/runtime/scripts/ci_pipeline_sim.py`: CI 설정을 merge하고 workflow/job rule을 오프라인으로 평가한다. GitLab CI Lint API는 MR, web, schedule pipeline과 변수를 시뮬레이션하지 못하기 때문이다.
- `k3s/runtime/scripts/test-ci-pipeline-scenarios.py`: 시나리오별 생성 job, 모든 경로에 대한 불변식(MR에서 build/migrate/deploy 없음, runtime-validate는 MR 제외, needs 충족, mutation은 manual)을 검사한다.
- 교차 검증: "Dev push + 모든 경로 변경" 결과(19 job, `when` 포함)가 Lint API dry-run(ref=Dev)과 일치했다. ref=Dev_infra dry-run은 서버가 workflow:rules로 거부했고, 시뮬레이터 결과와 같았다.

### 결정과 후속 작업

- **변수 없는 Dev web pipeline**: 생성하지 않는다. 전체 재검증 ops task `OPS_TASK=validate-all`은 후속 후보다.
- **runtime-validate는 MR 제외**: protected 운영 secret File Variable(`BACKEND_PROD_SECRET_ENV`, `REDIS_PROD_SECRET_ENV`)을 읽으므로 Dev push와 config-only web에서만 돈다. 후속 작업: secret 없이 도는 정적 검증 버전을 만들어 MR에서 실행한다.
- **MR 대상**: target이 Dev인 MR만 검증한다. Dev_xx 브랜치로 가는 MR 검증이 필요해지면 후속으로 확장한다.
- **schedule**: 알려진 `OPS_TASK`가 있을 때만 허용하지만, 현재 schedule에서 도는 job은 없다(drift 검사 Phase에서 추가).
- **ci-shared 경로**: `.gitlab-ci.yml`, `.gitlab/common.yml` 변경은 여전히 여러 mutation job을 (manual로) 생성한다. deploy trigger에서 ci-shared를 빼는 것은 경로 재구성 Phase의 몫이다.

## Phase 2: 배포 추적성과 outdated 배포 방지 (완료)

### environment

| job | environment | tier |
| --- | --- | --- |
| cnpg-deploy | `dev/database-topology` | development |
| database-migrate | `dev/database-schema` | development |
| backend-deploy, backend-config-deploy | `dev/backend` (공유) | development |
| redis-deploy | `dev/redis` | development |
| agent-deploy / mcp-deploy | `dev/agent-server` / `dev/mcp-server` | development |
| kafka-deploy | `ci-infra/kafka` | development |

- `action`은 기본값(`start`)이다. 모든 mutation job이 deployment를 기록하고 "Prevent outdated deployment jobs"의 대상이 된다.
- read-only job(validate, `db-change-guard`, `cnpg-verify`)에는 environment를 두지 않는다. `action: verify`로도 배포 이력은 남지 않지만, `access_as: ci_job` 도입 후에는 environment가 있는 job이 그 environment의 impersonation 그룹(쓰기 권한)을 받기 때문이다.
- backend의 두 job은 environment를 공유한다. 그래야 옛 normal deploy가 더 새로운 config-only 배포를 되돌리는 것을 outdated 판정이 막는다. config-only web pipeline은 실행 시점의 Dev 최신 SHA에서 돌고 deployment가 그때 생성되므로 outdated로 걸리지 않는다. 같은 SHA의 push pipeline도 예외다. 이 environment 이력의 config-only 배포는 "그 SHA의 설정 + 당시 live 이미지"를 뜻한다.
- 계약 테스트(`test-ci-pipeline-scenarios.py`)가 위 표와 "read-only job에는 environment 없음"을 강제한다.

### "Prevent outdated deployment jobs"의 한계 (GitLab 소스로 확인)

- 판정: `deployment.id < environment의 마지막 성공 deployment id`면 outdated. **SHA가 같으면 예외.** deployment는 job의 needs가 끝나 실행 가능해질 때 생성된다.
- 한계 ① 같은 environment에 더 새로운 **성공** 배포가 없으면, 옛 pipeline의 manual job은 막히지 않는다(ec4dc886 kafka 사례).
- 한계 ② 병렬 pipeline에서 옛 commit이 늦게 실행 가능해지면 deployment ID가 더 커져서 outdated로 판정되지 않는다.
- 두 한계는 아래 **최신 desired state guard**로 막는다.

### 최신 desired state guard

- `k3s/runtime/scripts/require-latest-desired-state.sh <job>`: 모든 mutation job의 **첫 script 줄**에서 실행된다. `origin/Dev` tip을 fetch한 뒤(`--depth=1`, job token) job의 desired-state 경로를 `CI_COMMIT_SHA`와 Dev tip 사이에서 비교한다. 바뀐 경로가 있으면 kubectl 호출 전에 실패하고 바뀐 파일을 출력한다. 경로가 같으면 옛 pipeline이어도 실행된다(결과가 같으므로).
- fail-closed: fetch 실패, 알 수 없는 job, 섹션 누락, checkout에 없는 commit.
- 경로 정의: Phase 3부터 `.gitlab/paths/components.yml`에서 생성되는 `.gitlab/paths/desired-state-paths.txt`에 job별 섹션으로 둔다. 각 섹션은 job의 `rules:changes` 경로 전부와 이미지 소스(`BE/**`, `AI/<service>/**`, `AI/contracts/**`, `database/migrations/**`), 배포·검증 스크립트를 포함한다.
- 계약 테스트(`test-ci-pipeline-scenarios.py`): 섹션 집합 = mutation job 집합, `rules:changes` ⊆ guard 경로, 필수 이미지 소스 포함, guard가 첫 script 줄, git 설치. 동작 테스트: `test-require-latest-desired-state.sh`(ec4dc886 kafka 사례, 무관한 변경은 통과, fetch 실패 fail-closed 포함).
- `database-migrate`의 guard 경로는 Phase 1의 넓은 trigger 목록(애플리케이션 경로 포함)을 그대로 포함하므로, 애플리케이션만 바뀐 새 commit도 옛 migrate를 막는다. 경로 재구성 Phase에서 trigger와 함께 좁힌다.

### resource_group

- 이름은 바꾸지 않는다(`saddallar-db-migration`, `runtime-deploy`, `infra-kafka-deploy`).
- `runtime-deploy`를 쪼갤 수 있는지 검토했다: backend와 redis는 반드시 공유해야 한다(Redis Secret generation 교차 검사, prune이 backend/redis Secret 계열을 삭제). agent/mcp는 정합성상 분리할 수 있지만 얻는 것이 동시 배포뿐이라 공유를 유지한다.
- 후속 작업: DB 그룹(`saddallar-db-migration`)과 kafka 그룹의 process_mode 정책을 정한다. 현재 GitLab 기본값(`unordered`)이며, 정책 파일과 configure 스크립트는 `runtime-deploy`만 다룬다.

### 원래 계획의 3·4번 점검 (Phase 2.5로 대체됨)

- cnpg-deploy는 수렴 → runtime gate 연속 3회 통과까지 resource_group lock을 쥐고, job timeout 예산 검사 덕분에 도중에 죽지 않는다. 의도를 충족한다.
- database-migrate: job `timeout: 15m`을 명시했다. Flyway Job은 `activeDeadlineSeconds: 240`이다. 남은 구멍: migration 도중 sync standby를 잃으면 PostgreSQL backend가 SyncRep 대기로 DDL lock을 쥔 채 남는다. 사람이 확인하고 cancel한다([runbook 6.4](runbooks/cnpg-deploy-failure.md)).

### GitLab UI 설정

- Settings → CI/CD → General pipelines → **Prevent outdated deployment jobs**: 켬
- 같은 곳의 **Allow job retries for rollback deployments**: 끔. 롤백은 Git revert로 한다. 옛 cnpg/kafka 배포를 retry해서 topology를 되돌리는 경로를 없앤다. 가장 최근 배포의 retry는 outdated가 아니므로 계속 가능하다.

## Phase 3: trigger 정책 재구성 (완료)

### 단일 출처

- `.gitlab/paths/components.yml`: component별 `src` / `state` / `ci-own`, `ci-shared`, job → (component, class) 매핑. GitLab include가 아니라 데이터 파일이다.
- `k3s/runtime/scripts/ci_paths.py`
  - `sync`: CI YAML의 `rules:changes` 인라인 목록(주석 보존)과 생성 파일 `.gitlab/paths/desired-state-paths.txt`(최신 desired state guard), `.gitlab/paths/db-change-guard-paths.txt`(db-change-guard)를 다시 쓴다.
  - `check`: 셋이 components.yml과 일치하는지 검사한다(`ci-policy-check`가 실행).
  - `print JOB`: 붙여 넣을 목록을 출력한다.
- `!reference`와 anchor는 쓰지 않는다. 평가기와 `yaml.safe_load` 기반 계약 테스트가 읽을 수 없기 때문이다.

### trigger 규칙

| class | trigger | job |
| --- | --- | --- |
| validate | src ∪ state ∪ ci-own ∪ ci-shared (+ validate-extra) | backend/agent/mcp-test, runtime-validate, database-verify, cnpg/kafka-validate |
| build | src ∪ state ∪ ci-own | backend/agent/mcp/flyway-build |
| deploy | src ∪ state ∪ ci-own (**ci-shared 제외**) | 모든 migrate/deploy job |

- `uses`로 공유 pseudo-component(`runtime-shared`, `ai-shared`, `profile`)를 참조한다. Flyway의 `app-coupled`는 Phase 4에서 삭제할 한 줄이다.
- **D2 (목표 구조와의 차이):** 이미지 component의 build는 state도 포함한다. deploy가 이미지 태그로 `CI_COMMIT_SHA`를 쓰므로, state만 바뀐 push에도 그 SHA의 이미지가 있어야 하기 때문이다. 후속 작업: 내용 기반 이미지 태그.
- **D4:** 최신 desired state guard 경로 = deploy trigger ∪ guard-extra. ci-shared는 제외한다(CI 파일 수정이 옛 pipeline을 막지 않음). `rules:changes` ⊆ guard 계약은 유지한다.
- **D5 (Phase 4 merge 전 수정):** db-change-guard는 **DB 상태를 실제로 바꾸는 경로만** 비교한다. CNPG = `state`(`k3s/database/cloudnative-pg`의 `kustomization.yaml`, `base/`, `overlays/`, `environments/`), Flyway = `database/migrations/**`만.
  - 처음 결정은 src ∪ state ∪ ci-own이었다. 그 결과 Phase 3 merge pipeline #221612(590cfa64)에서 CI 리팩터링 커밋(`.gitlab/cnpg.yml`, CNPG 스크립트, `.gitlab/database.yml`)을 "CNPG + Flyway 동시 변경"으로 오판해 guard가 실패했다. Phase 4 커밋도 같은 모양이라, 그대로였다면 `database-migrate`가 돌지 않아 GRANT가 적용되지 않고 `db-schema-check`가 계속 실패했을 것이다.
  - Flyway 쪽 판단 근거: `database/Dockerfile`(Flyway 이미지 버전과 설정)과 `k3s/database/flyway/flyway-job.yaml`(Job 실행 방식)은 **어떤 migration을 적용할지 바꾸지 않는다.** 스키마와 데이터를 바꾸는 것은 migration 파일뿐이다. 이미지나 Job 변경은 새 migration 없이 `migrate`를 돌려도 DB가 바뀌지 않는다. 따라서 제외한다. Flyway 메이저 버전 업그레이드는 이력 테이블 형식을 바꿀 수 있지만, topology 변경과 겹치는 위험은 migration 파일 변경과 성격이 다르다. 그런 업그레이드는 별도 pipeline으로 다룬다(운영 판단).
  - `ci_paths.py`는 `only:` 목록이 component 경로의 부분집합인지 검사한다. 테스트: 시나리오(Phase 3/4 커밋 모양, CNPG 스크립트만, environments/dev + migration), guard 동작 테스트(1)~(5).
- **D6:** README와 문서는 trigger가 없다. Kafka `bootstrap/**`은 validate만 trigger한다.

### 공유 경로 소유

| 경로 | 소유 |
| --- | --- |
| `AI/contracts/**` | ai-shared src (agent, mcp) |
| `k3s/runtime/overlays/**`, `k3s/runtime/pruning/**` | runtime-shared state (backend, redis) |
| `k3s/runtime/scripts/{materialize,cleanup,validate}-runtime-inputs.sh`, `sync-runtime-config.sh` | runtime-shared ci-own |
| `deploy-backend-runtime.sh`, `prune-runtime-generations.sh` | backend ci-own |
| `deploy-redis-runtime.sh` | redis ci-own |
| `*-ai-runtime*.sh` | ai-shared ci-own |
| `require-latest-desired-state.sh`, `k3s/runtime/gitlab/**`, `.gitlab/paths/**`, `.gitlab/ci-policy.yml` | ci-shared |
| 그 밖의 `k3s/runtime/scripts/test-*`, `ci_pipeline_sim.py`, `ci_paths.py`, `configure-gitlab-resource-group.py` | trigger 없음 (ci-policy-check가 매번 실행) |
| `k3s/ACTIVE_PROFILE` | profile state (backend, redis, agent, mcp) |
| `k3s/database/cloudnative-pg/scripts/**` | cnpg ci-own (database-migrate는 guard-extra로만) |

### ci-policy-check

- MR(target Dev)과 Dev push에서 `changes` 조건 없이 항상 실행한다. 내용: `ci_paths.py check`, 시나리오/계약 테스트, guard 동작 테스트. cluster, Secret, GitLab API 접근이 없고, mutation job의 needs가 아니다.
- 이미지: `alpine:3.20@sha256:d9e853e8…`. python/PyYAML/bash/git은 `apk add`로 설치한다(**Alpine 패키지 미러 접근이 유일한 네트워크**). 네트워크를 완전히 없애려면 사전 설치 이미지(ECR)를 후속으로 둔다.
- **"Pipelines must succeed"**: GitLab 문서상 pipeline이 없는 MR은 merge할 수 없다. ci-policy-check가 모든 MR→Dev에서 항상 생성되므로 문서만 바뀐 MR도 pipeline을 가진다(시나리오 테스트로 강제).

### 검증

- change matrix 전체와 "ci-shared만 바뀌면 build/migrate/deploy 0개", "CNPG만 바뀌면 mutation은 cnpg-deploy뿐", "문서만 바뀐 MR은 ci-policy-check만"을 `test-ci-pipeline-scenarios.py`로 강제한다.
- Lint API dry-run(Dev push, 모든 경로 변경)과 평가기가 20 job, `when`까지 일치한다.

### 남은 공백

- Redis manifest만 바뀐 MR에는 실질 검증 job이 없다(`runtime-validate`는 protected secret 때문에 MR 제외). secret 없는 정적 검증 버전이 후속 작업이다.

## Phase 4: Flyway build/migrate 분리와 스키마 버전 가드 (완료)

### trigger와 needs

- components.yml에서 flyway의 `app-coupled`를 삭제했다. `flyway-build`와 `database-migrate`는 Flyway 경로(`database/migrations/**`, `database/Dockerfile`, `database/scripts/**`, `k3s/database/flyway/**`, `.gitlab/database.yml`)만 trigger한다. **`database-migrate`의 guard 경로도 Flyway 경로 + CNPG verifier로 좁아졌다**(Phase 2의 "guard 경로가 넓음" 해소).
- `database-verify`는 `validate-uses: [backend]`로 BE 변경에서도 계속 돈다(Hibernate validate 스키마 smoke test).
- `backend-deploy`/`agent-deploy`/`mcp-deploy`의 `needs: database-migrate`, `agent-build`/`mcp-build`의 `needs: database-verify`를 `optional: true`로 바꿨다. `database-migrate`는 app build를 더 이상 기다리지 않는다.
- 같은 pipeline에 migration 변경이 있으면 `database-migrate`(manual) → `db-schema-check` → `backend-deploy`/`mcp-deploy` 순서가 needs로 보장된다. manual job을 optional needs로 둔 job은 그 job이 성공할 때까지 기다린다.

### 스키마 버전 가드 (D1: C = 앱 검증 A + 상태 검사 B)

- (A) 현행 유지: Backend `ddl-auto: validate`. 엔티티 불일치 → readiness 실패 → rollout status 실패. 앱은 Flyway를 실행하지 않는다.
- (B) `db-schema-check`(read-only, stage migrate, environment 없음, DB `resource_group` 공유, `backend-deploy`/`mcp-deploy`가 needs로 가짐)와 `database-migrate` 사후 검사가 `k3s/database/flyway/scripts/verify-schema-version.sh`를 실행한다. 조건: live `flyway_schema_history`의 성공한 versioned migration 집합 == `database/migrations`, `success=false` 행 없음, primary에서 읽음. 실패 메시지는 missing(DB에 없는 버전 + "해당 migration을 포함한 pipeline의 database-migrate를 먼저 실행한 뒤 이 job을 retry"), ahead(DB가 앞섬), failed-rows, unreadable을 구분한다.
- 권한: `saddallar_monitor`에 `flyway_schema_history` SELECT만 추가했다. 조건부 Flyway migration `V202609251200__grant_monitor_read_flyway_history.sql`이 role이 있을 때만 GRANT한다. `database-verify`의 임시 DB에는 role이 없어서 건너뛴다. 로컬 PG16(CNPG와 같은 구성: DB 소유자가 앱 계정, `CREATE DATABASE … OWNER …`로 생성)에서 CONNECT, `public` USAGE, GRANT 전후의 SELECT, 다른 앱 테이블 거부를 확인했다. CNPG initdb는 PUBLIC 권한을 회수하지 않는다(`pkg/management/postgres/initdb.go`).
- 공통화: CNPG runtime verifier의 collector를 `k3s/database/cloudnative-pg/scripts/pg-collector.sh`와 `pg-collector-job.yaml`(digest 고정, DB 이름과 SQL 파일 주입)로 분리했다. 두 사용처가 같은 코드를 쓰고, SQL은 `sql/*.sql` 파일이다(계약 테스트: SELECT 한 문장, kubectl 동사 허용 목록).
- 검증: 단위 테스트, 가짜 kubectl 동작 테스트, **실제 Flyway 11.15.0 + PG16 end-to-end**(repo migration 14개 적용 → 모니터링 계정으로 읽기 → PASS, 이력 한 줄 삭제 → FAIL[missing]).
- 운영 절차: [runbook 7절](runbooks/cnpg-deploy-failure.md).

### 남은 공백

- (A)도 (B)도 migration의 **내용**(checksum)이 파일과 같은지는 보지 않는다. `database-migrate`의 Flyway `validate`가 이를 담당한다.
- MCP의 스키마 호환성은 버전 일치로만 보장한다(MCP 쪽에는 ORM 검증이 없음).

## Phase 6: ops/실험 흐름 분리 (완료)

### web pipeline 변수 × 생성 job

Dev 브랜치 **Run pipeline**에서만 생긴다. push/MR pipeline에는 ops job이 0개다(계약 테스트).

| 변수 | 허용 source | 생성 job |
| --- | --- | --- |
| `OPS_TASK=cnpg-verify` | web, schedule | `cnpg-verify` (read-only, manual) |
| `OPS_TASK=schema-verify` | web, schedule | `schema-verify` (read-only, manual) |
| `OPS_TASK=cnpg-switchover` + `OPS_TARGET_INSTANCE=saddallar-db-<n>` | web | `cnpg-switchover` (manual) |
| `OPS_TASK=cnpg-hibernate` | web | `cnpg-hibernate` (manual) |
| `OPS_TASK=cnpg-resume` | web | `cnpg-resume` (manual) |
| `OPS_TARGET=backend` | web | backend-test, database-verify, runtime-validate, backend-build, db-schema-check, `backend-deploy`(manual) |
| `OPS_TARGET=redis` | web | runtime-validate, `redis-deploy`(manual) |
| `OPS_TARGET=agent-server` | web | agent-test, agent-build, `agent-deploy`(manual) |
| `OPS_TARGET=mcp-server` | web | mcp-test, mcp-build, db-schema-check, `mcp-deploy`(manual) |
| `OPS_TARGET=flyway` | web | database-verify, flyway-build, `database-migrate`(manual) |
| `OPS_TARGET=cnpg` | web | cnpg-validate, `cnpg-deploy`(manual) |
| `OPS_TARGET=kafka` | web | kafka-validate, `kafka-deploy`(manual) |
| `RUNTIME_CONFIG_ONLY=true` | web | 기존과 같음(Phase 1 표) |
| 위 흐름 두 개 이상 동시 지정, 알 수 없는 값 | - | pipeline 없음 |

`DEPLOY_FREEZE=true`(project CI/CD Variable)가 켜져 있으면 모든 pipeline에 `freeze-notice`(경고)가 추가된다. `OPS_TARGET`은 components.yml 이름이며 `ci_paths.py sync`가 각 job의 reconcile rule을 생성하고 `check`가 강제한다.

### 결정 (D1–D9)

- **D1 reconcile**: 별도 job을 만들지 않고 기존 job에 `OPS_TARGET` web rule을 첫 rule로 추가했다(생성: `ci_paths.py`). deploy 계열은 manual + `allow_failure: false`, 검증/build는 자동이다. 기존 desired-state guard와 environment가 그대로 적용된다.
- **D2 `RUNTIME_CONFIG_ONLY`**: 이번 Phase에서는 현행 유지(흡수 안 함). 후속 작업 참고.
- **D3 environment**: 읽기 전용 ops(`cnpg-verify`, `schema-verify`)는 environment가 없다. 변경 ops(`cnpg-switchover`, `cnpg-hibernate`, `cnpg-resume`)는 `dev/ops/database`(tier development, slug `dev-ops-database-o7523l`, 오프라인 계산)에 기록한다. topology/schema 배포 이력과 섞이지 않고, desired-state guard 대상이 아니다(Git revision이 아니라 live cluster에 작용).
- **D4 플러그인**: `kubectl-cnpg` 1.30.1(Operator와 같은 버전)을 sha256 고정으로 설치한다(`install-kubectl-cnpg.sh`). Operator를 올리면 같은 MR에서 pin을 올린다(CNPG README Operator 절차 9번).
- **D5 hibernation**: annotation `cnpg.io/hibernation`은 Git 밖에 둔다. `kubectl apply`가 이 annotation을 지우지 않는 것을 k3s v1.33에서 확인했다. 대신 `cnpg-deploy`(apply 전), runtime verifier(`cluster.not_hibernated` gate), schema 검사가 hibernation 상태에서 즉시 실패하고 `OPS_TASK=cnpg-resume`을 안내한다.
- **D6/D7 loadtest, fault**: 이번 Phase에서 제외했다(후속 작업).
- **D8 freeze**: `DEPLOY_FREEZE`는 project CI/CD Variable이다. 켜지면 Dev push의 auto 배포 rule 앞에 있는 freeze rule이 manual로 바꾼다. 이미 생성된 pipeline에는 영향이 없다.
- **D9 profile 조합**: `check-profile-combo.py`가 `k3s/ACTIVE_PROFILE` × CNPG dev overlay를 검사한다. `ha × single`만 경고(통과), 나머지 5개 조합은 OK, 알 수 없는 값은 실패. `ci-policy-check`(모든 MR/push)와 `validate-cnpg.sh`에서 실행한다.

### ops job 공통 규칙

- rule: `Dev` + `web` + 자신의 `OPS_TASK`일 때만 manual, `allow_failure: false`. 그 외 never. `needs: []`.
- `resource_group: saddallar-db-migration`: cnpg-deploy, database-migrate, 검증 job과 직렬화된다.
- 스크립트는 `ops-common.sh`(context/namespace/current-context 이중 확인, `kube()` wrapper)를 공유한다. 변경 호출은 스크립트마다 하나뿐이고 모든 사전 점검 뒤에 온다(정적 계약 테스트): switchover는 `kubectl cnpg promote`, hibernation은 `annotate … cnpg.io/hibernation`.
- 사후 확인은 `cnpg-runtime-wait.sh`(cnpg-deploy와 공유, live verifier 연속 3회 PASS, 실패 시 streak reset)를 쓴다. 실패하면 진단 번들을 남기고 멈춘다. 자동 원복은 없다.
- 마지막 줄은 `RESULT:`이다. 보고서는 artifact `cnpg-verify-report/`.

### 검증

- 오프라인: `test-cnpg-ops.sh`(가짜 kubectl/플러그인/verifier, 51건: 거부 경로는 모두 변경 호출 0회, 성공 경로는 정확히 1회, 사후 실패 시 재시도·원복 없음), hibernation 경로(deploy/verifier/schema), `test-profile-combo.py`, 시나리오 테스트(작업별 생성 job, environment, schedule 거부). 새 테스트는 mutation 19건을 모두 잡는다(처음 놓친 3건은 테스트를 보강해 잡음).
- GitLab: CI Lint valid, Lint dry-run(ref=Dev) 21 job과 `when`이 시뮬레이터와 일치.
- **agent RBAC(커밋 2 검증 근거)**: runtime-dev agent ServiceAccount에서 `kubectl auth can-i`로 `patch clusters.postgresql.cnpg.io --subresource=status`, `list persistentvolumeclaims`, `get nodes`가 모두 `yes`임을 운영자가 확인했다(2026-09-25). 다른 필요 권한(get clusters, patch clusters, list pods)은 기존 cnpg-deploy가 이미 쓰고 있다.
- 운영 절차: [HA 실험 runbook](runbooks/ha-experiment.md), [EC2 전체 중지/시작 runbook](runbooks/ec2-stop-start.md).

### 후속 작업

- **`RUNTIME_CONFIG_ONLY` 흡수 (D2)**: `OPS_TASK=backend-config`(+ `REDIS_CONFIG=true`)로 옮기고, 한 Phase 동안 `RUNTIME_CONFIG_ONLY=true`를 별칭으로 유지한다. 두 방식이 같은 job 집합을 만든다는 것을 시나리오 테스트로 강제한 뒤 별칭을 제거한다.
- **k6 시나리오(로컬 실행) + 부하 runbook**: 실험 준비 때 별도 작업. 실행 위치(D6) 검토 결과를 반영한다.
- **primary fault 주입 ops task**: 실험 준비 때 별도 작업(예: `OPS_CONFIRM=saddallar-db` 필수, before/after primary와 복구 시간 artifact, runbook 6.5 연계).
- **access_as 설계 반영**: `dev/ops/database` 그룹용 Role(`clusters` get/patch, `clusters/status` patch, pods/pvc list, nodes get)을 [agent-access-as.md](design/agent-access-as.md) 표에 추가했다. 구현은 그 문서의 전환 순서를 따른다.
- **CI 이미지 확인**: `test-cnpg-ops.sh`는 로컬 bash/GNU 환경에서만 실행했다. 첫 `cnpg-validate` 실행에서 CI 이미지(busybox 도구)로 통과하는지 확인한다.
- schedule에서 도는 read-only task는 아직 등록하지 않았다(drift 검사 후보).

## Phase 7: 배포 정책 확정 (완료)

### 배포 성공 조건 강화

- `k3s/runtime/scripts/verify-app-rollout.sh`(읽기 전용: `auth can-i`, `get`, `get --raw` Pod proxy, `logs`)가 `rollout status` 뒤에 실행된다. 조건: generation 관찰, 모든 replica updated/ready/available, 이전 ReplicaSet Pod 없음, 현재 Pod 전부 Running/Ready, **container status 이미지 == `…:${CI_COMMIT_SHA}`**, `restartCount == 0`, HTTP 2xx(backend: readiness + `deploydb` + `deployredis` group, agent-server·agent-worker·mcp-server: `/health`). apply 전에 `--preflight`로 RBAC(`get pods/proxy` 포함)를 확인한다.
- Pod 접근은 API server Pod proxy로 한다(E1: exec, port-forward, 일회성 Pod 없음).
- `show-details: never`에서는 `/actuator/health/db` 같은 component 경로가 404다(Spring Boot 4.1.1 `HealthEndpointSupport`, 소스 확인). 그래서 배포 확인 전용 health group `deploydb`(db), `deployredis`(redis)를 env로 추가했다. group root는 세부 정보 없이 UP/DOWN을 반환한다. readiness group은 그대로 둔다(E1: DB 장애가 모든 Backend Pod를 Service에서 빼는 것을 막음).
- 실패하면 진단(Pod, ReplicaSet, events, 현재/이전 로그)을 남기고 실패한다. 자동 rollback은 없다. rollout 실패 시 동작과 되돌리기: [앱 배포 실패 runbook](runbooks/app-deploy-failure.md).
- redis와 kafka는 manual이므로 이번에 강화하지 않았다(후속 작업).

### component별 고정 정책

- 전역 `RUNTIME_DEPLOY_MODE`를 한 번에 제거했다(E3). 변수, rule 두 벌, job 안의 값 검사를 없앴다. 당시 값이 `manual`이었고, **`auto`로 바꾸면 `redis-deploy`와 `database-migrate`까지 자동이 되는 구조**였다. 제거 후에는 Git의 rule이 정책이다. project 변수가 남아 있어도 영향이 없다(시나리오 테스트).
- `DEPLOY_FREEZE` rule은 자동 배포 3개에만 남았다. 항상 manual인 job에는 필요 없어서 지웠다.
- 계약 테스트: Dev push에서 자동이 될 수 있는 mutation job은 정확히 `backend-deploy`, `agent-deploy`, `mcp-deploy`이고, 각각 앞에 같은 changes의 freeze rule이 있다.

### 자동 배포와의 상호작용

1. **migration이 있는 push**: `database-migrate`(manual) → `db-schema-check` → `backend-deploy`/`mcp-deploy`(auto) 순서는 needs가 보장한다. migrate를 누르지 않으면 자동 배포는 계속 대기한다. **의도된 동작이다**: 스키마보다 앱이 먼저 올라가지 않는다. 새 `migration-pending-notice`(test stage 경고, `database/migrations` 변경 push에서만)가 대기 이유를 pipeline에 표시한다. agent는 스키마를 쓰지 않으므로 기다리지 않는다.
2. **superseded**: `require-latest-desired-state.sh`는 "더 새로운 Dev 커밋이 이 job의 desired state를 바꿨다"가 확실할 때만 **exit 3**을 낸다. fetch 실패, 모르는 커밋, 비교 실패는 계속 exit 1이다. 자동 배포 3개는 job 수준 `allow_failure: {exit_codes: [3]}`을 가진다. 그래서 superseded는 주황 경고(아무것도 배포하지 않음)로 보이고, 진짜 실패는 빨갛게 남는다. manual rule(freeze, reconcile)은 `allow_failure: false`를 명시한다. GitLab은 rule에 `allow_failure`가 있으면 exit code 기준을 지운다(`lib/gitlab/ci/pipeline/seed/build.rb` `allow_failure_criteria_attributes`, 소스 확인). 따라서 사람이 누른 오래된 manual job은 계속 실패로 보인다. Lint dry-run은 `allow_failure`를 boolean으로만 보여 주므로 exit code 부분은 소스 확인에 근거한다. **첫 superseded 사례에서 실제 표시를 확인한다.**
3. **resource_group `runtime-deploy` process_mode**: `oldest_first`를 유지한다(E3).

   | mode | 짧은 간격 push A → B (같은 component) | 결과 |
   | --- | --- | --- |
   | `oldest_first` | A의 배포가 먼저 시작하고 guard가 B의 변경을 보고 exit 3(아무것도 배포 안 함), 이어서 B 배포 | 배포 1회, 주황 경고 1개, 실패 0 |
   | `newest_first` / `newest_ready_first` | B가 먼저 배포되고, 나중에 시작하는 A는 GitLab이 script 전에 "failed outdated deployment job"으로 실패 처리 | 배포 1회, **빨간 실패 1개**(guard exit code로 완화 불가) |
   | `unordered` | 순서 보장 없음 | 사용하지 않음 |

   A와 B가 서로 다른 component만 바꿨다면 A도 guard를 통과해 정상 배포된다(순서대로 둘 다 배포).
4. **rollback**: rollback retry를 껐으므로 기본은 Git revert MR이다(약 15–20분, 최근 Dev pipeline 30개 약 5–9분 기준). 긴급 대안(이전 SHA 이미지 고정 ops task)은 제안만 했다: [runbook 6절](runbooks/app-deploy-failure.md).

### 최종 change matrix

`ci_pipeline_sim.py`로 생성했다(`DEPLOY_FREEZE` 없음이 기본). `db-schema-check`는 읽기 전용 검사다. auto/manual은 job의 `when`이다.

| 경우 | validation (test) | build | migration (migrate) | deploy |
| --- | --- | --- | --- | --- |
| MR → Dev (어떤 경로든) | agent-test, backend-test, ci-policy-check, cnpg-validate, database-verify, kafka-validate, mcp-test | - | - | - |
| Backend만 | backend-test, ci-policy-check, database-verify, runtime-validate | backend-build | db-schema-check **auto** | backend-deploy **auto** |
| Agent만 | agent-test, ci-policy-check | agent-build | - | agent-deploy **auto** |
| MCP만 | ci-policy-check, mcp-test | mcp-build | db-schema-check **auto** | mcp-deploy **auto** |
| Backend + Flyway migration | backend-test, ci-policy-check, database-verify, db-change-guard, migration-pending-notice, runtime-validate | backend-build, flyway-build | database-migrate **manual**, db-schema-check **auto** | backend-deploy **auto** |
| MCP + Flyway migration | ci-policy-check, database-verify, db-change-guard, mcp-test, migration-pending-notice | flyway-build, mcp-build | database-migrate **manual**, db-schema-check **auto** | mcp-deploy **auto** |
| Flyway migration만 | ci-policy-check, database-verify, db-change-guard, migration-pending-notice | flyway-build | database-migrate **manual** | - |
| Redis manifest만 | ci-policy-check, runtime-validate | - | - | redis-deploy **manual** |
| CNPG manifest만 | ci-policy-check, cnpg-validate, db-change-guard | - | - | cnpg-deploy **manual** |
| Kafka manifest만 | ci-policy-check, kafka-validate | - | - | kafka-deploy **manual** |
| 공유 CI 파일만 (.gitlab-ci.yml) | agent-test, backend-test, ci-policy-check, cnpg-validate, database-verify, kafka-validate, mcp-test, runtime-validate | - | - | - |
| docs만 | ci-policy-check | - | - | - |
| Backend+Agent+MCP, DEPLOY_FREEZE=true | agent-test, backend-test, ci-policy-check, database-verify, freeze-notice, mcp-test, runtime-validate | agent-build, backend-build, mcp-build | db-schema-check **auto** | agent-deploy **manual**, backend-deploy **manual**, mcp-deploy **manual** |
| Backend + Flyway, DEPLOY_FREEZE=true | backend-test, ci-policy-check, database-verify, db-change-guard, freeze-notice, migration-pending-notice, runtime-validate | backend-build, flyway-build | database-migrate **manual**, db-schema-check **auto** | backend-deploy **manual** |
| web OPS_TARGET=backend | backend-test, database-verify, runtime-validate | backend-build | db-schema-check **auto** | backend-deploy **manual** |
| web RUNTIME_CONFIG_ONLY=true | runtime-validate | - | - | backend-config-deploy **auto** |
| web OPS_TASK=cnpg-verify | - | - | - | cnpg-verify **manual** |

- 모든 push 시나리오에서 자동 mutation은 `backend-deploy`, `agent-deploy`, `mcp-deploy`뿐이다(`check_invariants_for_every_path`).
- 교차 검증: "Dev push + 모든 경로" 22 job과 `when`이 GitLab Lint dry-run(ref=Dev)과 일치했다.

### GitLab 설정 확인 (운영자)

- process_mode 읽기 전용 확인:

  ```bash
  glab api projects/1446548/resource_groups/runtime-deploy | python3 -c 'import json,sys; print(json.load(sys.stdin)["process_mode"])'
  ```

- `oldest_first`가 아니면(Maintainer 이상, `api` scope token):

  ```bash
  CI_API_V4_URL=https://lab.ssafy.com/api/v4 CI_PROJECT_ID=1446548 \
    GITLAB_RESOURCE_GROUP_TOKEN=<token> \
    python3 k3s/runtime/scripts/configure-gitlab-resource-group.py
  ```

  스크립트는 `k3s/runtime/gitlab/resource-group-policy.env`의 값으로 맞추고 다시 읽어 확인한다. token과 응답 본문은 출력하지 않는다. token은 shell history에 남지 않게 입력한다.

### merge 후 수정: 첫 backend-deploy 실패 (7d01f90c)

- 증상: `App rollout verification: python3 is required.`, exit 1. 원인: `verify-app-rollout.sh`가 python3를 쓰는데, `.runtime-bash-deploy`(image `line/kubectl-kustomize`, Alpine + BusyBox)는 `bash git`만 설치했다. 로컬과 ci-policy-check에는 python3가 있어 테스트가 잡지 못했다.
- cluster 변경 없음: 실패 지점은 apply 직전의 `--preflight`다. 그 전에는 guard(git), 입력 materialize(로컬 파일), `kubectl apply --dry-run=client`, `get deployment redis`/`get secret`만 실행됐다.
- 수정: `.runtime-bash-deploy`가 `bash git python3`를 설치하고 셋 다 `command -v`로 확인한다(backend-, backend-config-, agent-, mcp-deploy).
- 재발 방지: `test-ci-tool-dependencies.py`(ci-policy-check). job의 script와 before_script, 그리고 거기서 부르는 저장소 스크립트를 재귀로 따라가며 명령 위치의 도구와 python `yaml` import를 모은다. 이를 image 목록(`ci_tool_deps.IMAGE_TOOLS`, `--probe`로 docker 재확인)과 `apk add`로 설치되는 것에 대조한다. 이번 설정(`bash git`만)을 음성 케이스로 포함한다.
- 실제 image 검증: `line/kubectl-kustomize:1.36.1-5.8.1`에서 옛 before_script는 같은 메시지로 실패했고, 새 before_script로는 `verify-app-rollout.sh` 동작 테스트 23건이 통과했다.

### 후속 작업

- **MCP 계약 호출(E2)**: `tools/list`를 exec 없는 일회성 Job(streamable-http initialize → tools/list, 이미지 digest 고정)으로 확인하는 방식. 지금은 `/health`와 실제 이미지 SHA만 본다.
- **redis/kafka 사후 검증 강화**: redis 인증 PING + backend `deployredis`, kafka broker 등록 3개 + under-replicated 0 + probe topic produce/consume.
- **긴급 이미지 고정 ops task**: [runbook 6절](runbooks/app-deploy-failure.md). ECR lifecycle 정책 확인이 먼저다.
- **`test-ai-runtime-env-delivery.sh` 기존 실패**: 커밋된 `k3s/mcp-server/env/prod.config.env`(`MCP_MODE=live`)와 테스트 기대값(mock)이 다르다. CI job에서 실행되지 않으며 Phase 7 변경과 무관하다. 담당자가 기대값을 정리한다.

## CI 성능 (측정 → 1단계 (f))

### 기준 측정 (2026-09-25, Dev push 10개, MR 8개, GitLab API + job 로그 타임스탬프)

| job | 대기 | 준비 | Gradle/도구 다운로드 | 의존성+컴파일 | 테스트/빌드 | 합계 |
| --- | --- | --- | --- | --- | --- | --- |
| backend-test | 162 | 5 | wrapper 6 | 67+47 | 105 | 238 |
| database-verify | 2 | 5 | apt 10, wrapper 6, Flyway CLI 5 | 57+41 | Flyway 9, smoke 25 | 156 |
| agent-test / mcp-test | 181 / 228 | 5 | pip uv 7 | uv sync 4 | 28 / 42 | 47 / 57 |
| backend-build | 2 | 5 | - | Dockerfile bootJar 74 | - | 104 |
| agent-build / mcp-build | 1 / 34 | 5 | - | pip install 44 / 22 | export 13 / 5 | 89 / 61 |

(중앙값, 초) 전체 변경 pipeline 222056: 554초. 가장 큰 단일 원인은 `k3s-ci` concurrent=2에 따른 test 대기이고, 그다음은 같은 커밋의 컴파일 3회와 매번 받는 Gradle 배포판(134MB), 의존성(122MB), Flyway CLI(277MB)다. 로컬 재현(같은 temurin, 2 CPU): 처음부터 실행한 의존성+컴파일 72초 vs 의존성이 캐시된 상태 18초.

### (f) 적용

- **CI job 이미지 digest 고정**: temurin, postgres service, buildkit, kubectl-kustomize, python:3.13-bookworm(alpine은 이미 고정). `test-ci-tool-dependencies.py`의 `ImagePinTest`가 모든 job과 service 이미지의 `@sha256:`를 강제한다. Dockerfile도 같은 원칙(테스트 = 배포)으로 고정했다: `FROM`, `# syntax=` frontend, 외부 이미지 `COPY --from=`(`DockerfilePinTest`가 강제하고, 중복 stage 이름도 금지). 모두 직전 CI 빌드 로그에 찍힌 digest와 같은 값이라 이미지 내용은 바뀌지 않는다. 이때 `BE/Dockerfile`에서 파일 전체가 두 번 들어 있던 문제(`builder` stage 중복, 앞쪽 ENTRYPOINT 줄에 `# syntax…`가 붙음)를 발견해 한 벌로 정리했다. 배포되던 것은 마지막 stage(깨끗한 두 번째 복사본)였으므로 결과 이미지는 같다(로컬 빌드: ENTRYPOINT, USER 10001, Java 17.0.20 확인).
- **agent/mcp test**: `ghcr.io/astral-sh/uv:0.12.19-python3.14-trixie-slim@sha256:…`(uv와 Python 3.14.7, `python:3.14-slim`과 같은 Debian trixie). job마다 하던 `pip install uv`를 없앴다. `uv sync --locked --dev`: `pyproject.toml`과 `uv.lock`이 어긋나면 실패한다. 로컬에서 같은 이미지로 agent 694개, mcp 199개 테스트 통과.
- **AI 이미지가 `uv.lock`을 그대로 설치** (lock은 적용 직전에 `uv lock --upgrade`로 최신화: 당시 lock이 운영 이미지보다 오래돼 그대로 쓰면 openai 3.19.2 → 3.7.0 같은 다운그레이드가 되기 때문. 최신화 뒤 새 lock 이미지와 범위 최신 설치 이미지의 차이는 agent 69개, mcp 37개 패키지 모두 0이었다): 기존 이미지는 `pip install .`로 `pyproject`의 `>=` 범위에서 빌드 시점의 최신 버전을 받았다. 그래서 **테스트한 의존성 조합과 배포 이미지가 달랐다**(당시 이미지와 lock의 차이: agent 40줄, mcp 29줄. 예: anyio 4.15.0 → 4.15.1, httpcore2 2.12.0 → 2.13.1). 이제 builder stage가 digest 고정 uv로 `uv sync --frozen --no-dev --no-install-project`를 한다. 새 이미지는 lock과 같다(플랫폼 전용 `pywin32`, `httpx2-jsfetch`, `tzdata` 제외). 로컬 빌드 시간: agent 43초 → 27초, mcp 39초 → 9초. import smoke 통과. 계약: `test-ai-ci-contract.py`(test job과 image의 uv 버전 일치, `--locked`/`--frozen`, `pip install` 없음).
- **database-verify**: `apt-get update/install wget ca-certificates`(약 10초, 26MB) 제거. 고정한 temurin 이미지에 wget과 CA가 있으며 `command -v wget`으로 확인한다. 도구 계약이 temurin과 uv 이미지까지 넓어졌다(docker `--probe`로 목록 확인).

### 이미지 digest 갱신 절차 (CI job 이미지와 Dockerfile base 공통)

대상: `.gitlab/*.yml`의 job/service 이미지, 네 Dockerfile(`BE`, `database`, `AI/agent-server`, `AI/mcp-server`)의 `FROM`, `# syntax=`, `COPY --from=`. 태그는 그대로 두고 digest만 바꾼다.

주기:
- **월 1회**(첫째 주): 모든 대상의 digest를 갱신하는 MR 하나. 같은 MR에서 AI 의존성 lock도 최신화한다(아래 5).
- **보안 공지 시 즉시**: 해당 base image(Temurin, Python, PostgreSQL, Flyway, BuildKit, uv 등)의 보안 공지가 나오면 그 이미지만 갱신하는 MR.

절차:
1. `docker buildx imagetools inspect <image>:<tag> --format '{{json .Manifest}}'`로 새 index digest를 확인한다.
2. 같은 이미지를 쓰는 모든 곳을 함께 바꾼다. 예: temurin은 `.gitlab/backend.yml`, `.gitlab/database.yml`, `BE/Dockerfile`, `ci_tool_deps.IMAGE_TOOLS`. uv는 AI test job 이미지와 두 Dockerfile의 `COPY --from=ghcr.io/astral-sh/uv:<같은 버전>@sha256:…`(계약 테스트가 버전 일치를 검사).
3. `python3 k3s/runtime/scripts/test-ci-tool-dependencies.py --probe`(docker)로 CI 이미지 도구 목록을 확인한다. 네 Dockerfile을 로컬에서 `docker build`한다.
4. MR pipeline(검증)과 Dev pipeline(빌드)을 확인한다. 앱 base가 바뀌면 배포된 서비스의 기능 확인을 하고, 되돌리기는 revert MR로 한다.
5. **AI lock 최신화**(월 1회): AI 이미지는 `uv.lock`을 그대로 설치하므로, lock을 갱신하지 않으면 배포 버전이 멈춘다. `pyproject.toml` 범위 안에서 최신화하고 CI 이미지로 테스트한다.

   ```bash
   UV=ghcr.io/astral-sh/uv:<CI와 같은 버전>-python3.14-trixie-slim@sha256:<CI와 같은 digest>
   for svc in agent-server mcp-server; do
     docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD/AI/$svc":/p -w /p --entrypoint "" "$UV" \
       sh -c 'uv lock --upgrade && uv sync --locked --dev && uv run pytest -q -p no:cacheprovider'
   done
   ```

   `uv lock --upgrade`가 출력한 변경 목록(`Updated x vA -> vB`)을 MR 설명에 붙인다. major 버전이 바뀐 패키지는 해당 기능을 배포 후 확인 목록에 넣는다. 보안 공지가 난 패키지는 월 주기를 기다리지 않고 `uv lock --upgrade-package <name>`으로 그 패키지만 올린다.

### 다음 단계

- **(e) runner 자원/동시성**: 제안과 적용 절차는 [k3s/infra/gitlab-runner/README.md](../k3s/infra/gitlab-runner/README.md)에 있다. (f) 효과를 측정한 뒤 적용한다.
- 후보: (d) BuildKit registry cache, (a) Gradle/Flyway가 담긴 CI 이미지 또는 PVC Gradle cache, (c2) backend-build가 backend-test의 jar를 재사용, ECR credential helper(build job마다 4초, 체크섬 미검증)를 build 이미지에 포함.
- 관측 스택 BestEffort(request/limit 없음): 후속 작업.

