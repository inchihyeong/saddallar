# CloudNativePG 운영 프로파일

`saddallar-db` Cluster의 공통 설정은 `base/`, 운영 프로파일은 `overlays/`에서 관리한다. Dev의 현재 desired profile은 `environments/dev/kustomization.yaml` 하나로 결정하며 CI 변수나 수동 job parameter로 profile을 선택하지 않는다. 로컬에서 확인할 때는 다음을 렌더링한다.

```bash
kubectl kustomize k3s/database/cloudnative-pg/environments/dev
```

Runtime 반영은 GitLab의 검증을 통과한 manual `cnpg-deploy` job으로만 수행한다. 이 job은 safe-transition/preflight/server dry-run을 거쳐 `environments/dev` 경로를 적용한다. root의 `kustomization.yaml`은 `environments/dev`의 로컬 편의용 alias다. `base/`와 개별 overlay는 직접 배포하지 않는다.

## 프로파일

| Profile | Instances | Sync | Placement |
| --- | ---: | --- | --- |
| `single` | 1 | 없음 | `database=postgres`와 `database-single=primary` 모두 만족 |
| `ha-async` | 3 | 없음 (asynchronous) | `database=postgres`, required anti-affinity on hostname |
| `ha-sync` | 3 | `ANY 1`, `dataDurability: required`, `failoverQuorum: true` | `database=postgres`, required anti-affinity on hostname |

공통으로 PostgreSQL image, `saddallar` DB, `saddallar_app` owner, `saddallar-db-app` Secret, resource requests/limits, 10Gi `local-path` 설정을 보존한다. `ha-sync`는 CloudNativePG 1.30의 `.spec.postgresql.synchronous` 계약을 사용한다.

## One-time node prerequisite

레포에는 기존 `database=postgres` selector만 있고 항상 켜둘 DB node의 identity/label은 없다. 운영자가 항상 켜둘 node를 먼저 정해야 한다. 현재 운영 의도는 app-01이지만 hostname은 코드나 manifest에 고정하지 않고 `database-single=primary` semantic label로 지정한다. `local-path` PVC를 사용하므로 app-01이 현재 PostgreSQL primary와 기존 data PVC가 있는 node인지 확인한다. 다른 node를 고르면 기존 local PV 데이터의 안전한 이동 계획을 먼저 수립해야 한다.

정한 node에 아래 명령을 운영자가 별도 변경 절차로 실행한다. 이 작업과 CI validation은 node label을 변경하지 않는다.

```bash
kubectl label node <ALWAYS_ON_DB_NODE> database-single=primary --overwrite
```

선택 node에는 기존 `database=postgres` label도 있어야 하고, `database-single=primary`는 cluster 안에서 이 node 하나에만 있어야 한다. `single` deploy는 유일한 designated node가 `Ready=True`이고 schedulable이며, 현재 Ready primary도 바로 그 node에 있을 때만 진행한다. app-02/app-03으로 자동 fallback하거나 primary를 자동으로 옮기지 않는다.

## Runtime 검증용 모니터링 계정 (`saddallar_monitor`)

`base/cluster.yaml`의 `spec.managed.roles`에 read-only 검증 계정을 선언한다. 모든 profile이 이 선언을 그대로 상속하며 `validate-cnpg.sh`가 속성을 고정 검사한다.

| 속성 | 값 |
| --- | --- |
| 이름 | `saddallar_monitor` |
| `login` | `true` |
| `inRoles` | `pg_monitor`만 |
| `superuser` / `createdb` / `createrole` / `replication` / `bypassrls` | 모두 `false` |
| `connectionLimit` | `3` |
| 비밀번호 | Secret `saddallar-db-monitor` (Git에 없음) |

`pg_monitor`로 `pg_stat_replication` 전체 컬럼, `pg_settings`(source/pending_restart 포함), `SHOW`/`current_setting()`, `pg_conf_load_time()`을 읽을 수 있다. `pg_file_settings`는 읽을 수 없으며 권한을 넓히지 않는다. `pg_reload_conf()`, `ALTER SYSTEM`, 설정 변경, 테이블 생성은 거부된다. managed role은 instance manager가 SQL로 반영한다. operator는 instance ServiceAccount의 Kubernetes Role에 `saddallar-db-monitor` Secret 읽기 권한을 추가하며, Pod template은 managed role을 참조하지 않는다(CNPG v1.30.1 `pkg/specs/roles.go`).

### Secret 생성 (운영자, 1회)

Secret은 `cnpg-deploy`로 managed role 선언을 반영하기 **전에** 만든다. Secret이 없으면 operator가 role 비밀번호를 설정하지 못한다. CNPG 요구사항: 타입 `kubernetes.io/basic-auth`, `username` 키 값은 role 이름과 같아야 하며, `cnpg.io/reload: "true"` 라벨이 있어야 비밀번호 변경이 즉시 반영된다.

runtime-dev cluster context에서 실행한다. 비밀번호는 출력하지 않는다.

```bash
kubectl config current-context   # runtime-dev cluster인지 확인

MONITOR_PASSWORD="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c 40)"
kubectl -n saddallar create secret generic saddallar-db-monitor \
  --type=kubernetes.io/basic-auth \
  --from-literal=username=saddallar_monitor \
  --from-literal=password="${MONITOR_PASSWORD}"
unset MONITOR_PASSWORD
kubectl -n saddallar label secret saddallar-db-monitor cnpg.io/reload=true
```

값을 출력하지 않고 확인한다.

```bash
# 기대값: kubernetes.io/basic-auth true
kubectl -n saddallar get secret saddallar-db-monitor \
  -o jsonpath='{.type} {.metadata.labels.cnpg\.io/reload}{"\n"}'
# 기대값: saddallar_monitor (username만 디코딩, password는 조회하지 않음)
kubectl -n saddallar get secret saddallar-db-monitor \
  -o jsonpath='{.data.username}' | base64 -d; echo
```

### 반영과 확인

1. managed role 선언이 포함된 커밋을 Dev에 반영하고 manual `cnpg-deploy`를 실행한다.
2. operator가 role을 반영했는지 확인한다. `reconciled`에 `saddallar_monitor`가 있고 `cannotReconcile`이 비어 있어야 한다.

   ```bash
   kubectl -n saddallar get cluster saddallar-db \
     -o jsonpath='{.status.managedRolesStatus}{"\n"}'
   ```

3. 이 확인이 끝난 뒤에만 runtime verifier(`verify-cnpg-runtime.sh`)를 사용하는 CI 변경을 Dev에 반영한다. 순서가 바뀌면 `database-migrate` preflight와 `cnpg-deploy` semantic 검증이 fail-closed로 실패한다.

비밀번호를 교체할 때는 같은 방식으로 새 값을 만들어 Secret의 `password`만 갱신한다(`kubectl -n saddallar create secret generic saddallar-db-monitor ... --dry-run=client -o yaml | kubectl apply -f -` 후 라벨 재확인).

## GitLab CI/CD

`.gitlab/cnpg.yml`은 MR/Dev의 CNPG 전용 변경을 자동 검증하고, Dev branch에서는 검증 성공 후 manual `cnpg-deploy`를 제공한다. Deploy는 `.k8s-deploy`의 GitLab Kubernetes Agent context `s15-fintech-finance-sub1/S15P21D103:runtime-dev`만 사용한다. Runner 내부 ServiceAccount 접근은 사용하지 않는다.

Deploy preflight는 context/namespace, 필요한 최소 RBAC(runtime 검증용 Job/log 권한 포함), 모니터링 Secret 존재, 기존 Cluster, 지원 profile, 금지된 direct transition, HA 대상일 때 서로 다른 hostname의 Ready/schedulable DB node 3개, single-node label 유일성 및 Ready/schedulable 상태, single 전환 시 current primary 위치를 확인한다. Profile 분류는 `scripts/cnpg_profiles.py` 하나를 deploy와 verifier가 공유한다.

이어서 server-side dry-run → `kubectl apply -k` → (A) Cluster 수렴 → (B) runtime semantic 검증 → (C) 연속 3회 통과 순으로 진행한다. **deploy 성공은 apply 성공이 아니라 PostgreSQL runtime이 목표 profile대로 동작함을 뜻한다.**

| 단계 | 기준 | 기한 |
| --- | --- | --- |
| (A) 수렴 | live spec이 목표 profile, instance Pod가 Running/Ready이고 role과 node가 맞음 | instance 수가 바뀌는 전환 `CNPG_CONVERGE_TOPOLOGY_SECONDS`(1200), 설정만 바뀌는 전환 `CNPG_CONVERGE_CONFIG_SECONDS`(300) |
| (B)(C) 검증 | `verify-cnpg-runtime.sh --expect-from=git` 10초 간격, 연속 3회 PASS. 한 번이라도 FAIL이면 카운터 초기화 | `CNPG_SEMANTIC_SECONDS`(300) |

**Job timeout 예산:** apply 전에 최악의 경우 필요한 시간 = 준비 240초 + 이번 전환의 수렴 기한 + semantic 기한 + 회차 초과분 180초 + 진단 180초를 계산한다. 이 값을 실제 적용되는 job timeout(`CI_JOB_TIMEOUT`, 프로젝트 Timeout·job `timeout:`·runner Maximum job timeout 중 가장 작은 값)에서 이미 지난 시간(`CI_JOB_STARTED_AT` 기준)을 뺀 값과 비교한다. 부족하면 아무것도 적용하지 않고 `preflight=FAIL(job-timeout-budget)`으로 끝난다. 기본값 기준 필요 시간은 설정만 바뀌는 전환 약 20분, instance 수가 바뀌는 전환 약 35분이다. 따라서 **프로젝트 Timeout과 `k3s-cd` runner Maximum job timeout을 모두 40분 이상**(권장 1시간)으로 둔다. 대안으로 `CNPG_CONVERGE_TOPOLOGY_SECONDS`를 낮출 수 있다. CI 밖에서 실행할 때는 `CNPG_LOCAL_JOB_TIMEOUT_SECONDS`로 timeout을 명시해야 하며, CI에서는 이 변수를 거부한다.

기한을 넘기면 교정 없이 실패하고 `cnpg-verify-report/` artifact에 진단 번들을 남긴다. 수렴에 실패한 경우에도 판정을 1회 실행해 리포트를 남긴다(성공으로 치지 않음). 로그는 collapsible section으로 나뉘고 마지막 줄은 `RESULT: preflight=…, apply=…, converge=…, semantic=…, replication_mode=…`이다. `replication_mode`는 runtime의 sync/async 모드가 목표와 맞는지만 따로 보여 주는 요약이며 성공 여부를 바꾸지 않는다.

**배포 이력과 오래된 pipeline:** `cnpg-deploy`는 `dev/database-topology`, `database-migrate`는 `dev/database-schema` environment에 배포를 기록한다. 두 job 모두 첫 단계로 `require-latest-desired-state.sh`를 실행한다. 이 pipeline 이후 Dev에서 해당 desired state가 바뀌었다면 아무것도 바꾸지 않고 실패한다. `cnpg-verify`는 read-only이므로 environment가 없다.

**긴급 강등(ha-sync → ha-async):** live가 정확히 ha-sync이고 desired가 정확히 ha-async인 전환만 "Ready/schedulable DB node 3개, 서로 다른 hostname 3개" 조건을 면제한다. instance 수가 같고 새 Pod를 스케줄하지 않는 설정 전용 전환이기 때문이다. 판단은 `cnpg_profiles.is_sync_demotion` 한 곳에서 한다. primary Pod가 Running/Ready여야 하고, 다른 전환과 금지 전환 규칙은 그대로다. 사후 gate는 완화하지 않는다. 실패 대응은 [CNPG deploy failure runbook](../../../docs/runbooks/cnpg-deploy-failure.md)을 따른다.

### Runtime verifier (`scripts/verify-cnpg-runtime.sh`)

read-only다. Kubernetes 쪽은 `get`/`logs`/`auth can-i`와 자기 검증 Job의 create/delete만 한다(동사 허용 목록을 계약 테스트로 강제). PostgreSQL 쪽은 digest로 고정한 검증 Job(`scripts/runtime-collector-job.yaml`)이 `saddallar-db-rw`에 `saddallar_monitor`로 접속해 SELECT 한 번을 실행한다. 판정 로직은 `scripts/cnpg_runtime_verify.py`에 있다.

- `--expect-from=git`: Git에서 렌더한 목표 profile 기준. `cnpg-deploy` 사후 검증에만 쓴다.
- `--expect-from=live`: live Cluster spec에서 도출한 profile 기준. `database-migrate` preflight와 `cnpg-verify`에서 쓴다. spec이 어느 profile에도 해당하지 않으면 FAIL.

Hard gate: Cluster `Ready` condition, `readyInstances`, `currentPrimary == targetPrimary ==` 실제 primary Pod, 1 primary + N-1 replica가 서로 다른 node에 있음, active PVC Bound, node label, 접속한 서버가 primary(`pg_is_in_recovery() = false`, 서버 IP = primary Pod IP), `pg_stat_replication` 집합 = replica 집합 + 전부 streaming, profile별 `synchronous_standby_names`와 `sync_state`. ha-sync에서는 추가로 `source ≠ default`, metadata 조회 성공 + runtime 값과 일치, `FailoverQuorum` status 일치. `status.phase`는 리포트에만 출력한다.

### DB 직렬화와 동시 변경 방지

`cnpg-deploy`, `cnpg-verify`, `database-migrate`는 같은 `resource_group: saddallar-db-migration`을 쓴다(계약 테스트로 강제). `database-migrate`는 migration 전에 `--expect-from=live` preflight를 실행하므로, 같은 pipeline에 CNPG 변경이 있어도 아직 바뀌지 않은 live topology 기준으로 판단한다. Dev push에서 DB 상태를 바꾸는 경로가 양쪽 다 바뀌면, 즉 CNPG manifest(`kustomization.yaml`, `base/`, `overlays/`, `environments/`)와 migration 파일(`database/migrations/**`)이 함께 바뀌면 `db-change-guard`가 실패하고, 이 job을 needs로 둔 `cnpg-deploy`와 `database-migrate`는 실행되지 않는다. `cnpg-deploy`와 `database-migrate`는 Dev push pipeline에서만 생성되므로, `rules:changes`로 판정할 수 없는 web/schedule pipeline에는 guard가 필요한 DB mutation job이 존재하지 않는다. CNPG profile 변경은 Flyway build/migration path에 포함하지 않는다.

### `cnpg-verify` (manual, 재적용 없이 재검증)

사람이 교정 조치를 한 뒤 Dev에서 **Run pipeline**에 `OPS_TASK=cnpg-verify`를 넣고 실행한 pipeline에서만 생성되며, 그 pipeline에는 이 job 하나만 생긴다.

이 `cnpg-deploy` 경로는 기존 `saddallar-db` Cluster만 update한다. Cluster가 없으면 거부하며 새 Cluster 생성은 하지 않는다. Cluster RBAC는 `get`/`patch`만 필수다.

### 운영 ops task (Phase 6)

Dev **Run pipeline**에서 `OPS_TASK`로만 생성된다(manual, DB resource group, environment `dev/ops/database`). 자동 원복은 없다.

- `cnpg-switchover` (`OPS_TARGET_INSTANCE=saddallar-db-<n>`): 사전 점검(live verifier PASS, 대상이 Ready이고 fence되지 않은 replica, ha-sync면 quorum) → `kubectl cnpg promote`(1.30.1 고정) → 새 primary 확인 + 연속 3회 PASS. `scripts/ops-cnpg-switchover.sh`.
- `cnpg-hibernate` / `cnpg-resume`: `cnpg.io/hibernation` annotation을 켜고 끈다(Pod 제거, PVC 유지). annotation은 Git 밖에 있으며, hibernation 중에는 `cnpg-deploy`·verifier·schema 검사가 `OPS_TASK=cnpg-resume`을 안내하며 실패한다. `scripts/ops-cnpg-hibernation.sh`.

절차: [HA 실험 runbook](../../../docs/runbooks/ha-experiment.md), [EC2 전체 중지/시작 runbook](../../../docs/runbooks/ec2-stop-start.md).

## Operator upgrade baseline (Phase 0)

Repository에는 CNPG Operator 설치 manifest/chart/values, 설치 스크립트, version pin 또는 Operator upgrade CI job이 없다. 따라서 **Operator installation is currently external/manual**이며 repository는 설치 source of truth나 현재 live version을 확정하지 않는다. 아래 Cluster manifest는 PostgreSQL operand인 `saddallar-db` 설정이지 Operator 설치 정의가 아니다. 기존 외부 설치 관리 경로를 먼저 찾아 같은 방식으로 Operator를 업그레이드해야 하며, 이번 변경에서 새 설치 방식을 만들지 않는다.

운영자가 현재 설치와 version을 확인할 때 사용할 read-only 명령:

```bash
kubectl -n cnpg-system get deployment
kubectl -n cnpg-system get deployment cnpg-controller-manager \
  -o jsonpath='{.spec.template.spec.containers[*].image}{"\n"}'
kubectl -n cnpg-system get deployment cnpg-controller-manager -o yaml
```

위 두 번째/세 번째 명령은 기본 Deployment 이름이 `cnpg-controller-manager`인 경우다. 첫 명령에 다른 이름이 나오면 그 이름으로 바꿔 조회한다. Custom Deployment 이름이거나 Helm 등으로 설치했을 수 있으므로 실제 Deployment 이름과 owner/release metadata를 확인하고 설치 source of truth를 식별한다. 이 작업에서는 명령을 실행하지 않았다.

목표는 Operator **1.30.0 → 1.30.1** maintenance upgrade다. 1.30.1은 2026-09-23 release로, pending failover stall/reversion, designated-primary ordering으로 인한 잘못된 standby 선택 가능성, Lease 획득 전 PostgreSQL startup timing window, unreachable old-primary demotion을 보강했고 gRPC-Go CVE 업데이트를 포함한다. 최신 버전이라는 이유가 아니라, HA/failover 실험을 수정된 primary-election 동작 위에서 시작하기 위한 baseline이다. 상세 내용은 [공식 1.30 release notes](https://cloudnative-pg.io/docs/1.30/release_notes/v1.30/)와 [1.30.1 release announcement](https://cloudnative-pg.io/releases/cloudnative-pg-1-30.1-released/)를 참조한다.

Operator upgrade와 PostgreSQL operand image upgrade는 별개다. Cluster `imageName`은 현재 PostgreSQL 16 image로 고정되어 있으며 이 작업에서 변경하지 않는다. Operator upgrade 때 Operator의 기본 operand image가 달라져도 명시된 `saddallar-db` image 설정을 바꾸지 않는다.

CloudNativePG 기본 upgrade 동작은 controller 변경 뒤 instance manager 갱신을 위해 managed PostgreSQL cluster에 rolling update를 시작할 수 있다. 현재 single instance에는 switchover할 replica가 없어 Pod 재기동 중 짧은 DB downtime 및 application reconnect가 발생할 수 있으므로 maintenance window를 확보한다. 이번 작업은 기본 동작을 유지하며 `ENABLE_INSTANCE_MANAGER_INPLACE_UPDATES=true`를 도입하지 않는다. [공식 Operator upgrade 문서](https://cloudnative-pg.io/docs/1.30/installation_upgrade/)를 참조한다.

### Operator 1.30.1 maintenance procedure

1. 서비스 영향 가능성을 공지하고 maintenance window를 확보한다.
2. 위 명령으로 설치 방식과 현재 image/version이 1.30.0인지 확인한다. 1.30.0이 아니면 현재 버전에 맞는 upgrade 경로를 먼저 검토한다.
3. `saddallar-db`의 현재 primary와 상태를 기록한다.

   ```bash
   kubectl -n saddallar get cluster saddallar-db -o wide
   kubectl cnpg status saddallar-db -n saddallar
   kubectl -n saddallar get pods -l cnpg.io/cluster=saddallar-db,cnpg.io/podRole=instance -L cnpg.io/instanceRole -o wide
   ```

4. 식별한 **기존 외부 설치 source of truth**를 사용해 Operator를 1.30.1로 올린다. repository에 설치 source가 없으므로 여기서는 apply/Helm 명령을 임의로 지정하지 않는다.
5. 실제 Operator Deployment가 정상 rollout됐는지 확인한다. 아래 기본 이름과 다르면 확인한 Deployment 이름으로 대체한다.

   ```bash
   kubectl -n cnpg-system rollout status deployment/cnpg-controller-manager
   kubectl -n cnpg-system get deployment
   ```

6. `saddallar-db` instance Pod가 재기동 후 모두 Ready인지와 primary 상태를 확인한다.
7. application을 통해 DB read/write smoke check를 수행한다.
8. CNPG status, namespace events, Operator logs에서 오류나 pending rollout이 없는지 확인한다.

   ```bash
   kubectl cnpg status saddallar-db -n saddallar
   kubectl -n saddallar get events --sort-by=.lastTimestamp
   kubectl -n cnpg-system logs deployment/cnpg-controller-manager --since=30m
   ```

9. CI ops job(`cnpg-switchover`)이 쓰는 `kubectl-cnpg` 플러그인은 `scripts/install-kubectl-cnpg.sh`에 Operator와 같은 버전(현재 `1.30.1`)과 sha256으로 고정돼 있다. Operator를 올리면 이 pin도 같은 MR에서 올린다(공식 release의 `cnpg_<version>_checksums.txt`로 sha256 확인).
10. 위 확인이 끝난 뒤에만 아래 Phase 1 `ha-async` 전환을 시작한다. 실험을 1.30.0에서 먼저 시작한 뒤 1.30.1로 중간 업그레이드하는 순서는 권장하지 않는다.

## Upgrade 후 HA 실험 (Phase 1–4)

### Phase 1 — `ha-async`

1. 추가 DB worker 두 대를 기동하고 Kubernetes에서 세 DB node가 Ready/schedulable이며 `database=postgres` label이 있는지 확인한다.
2. active profile을 `single`에서 `ha-async`로 바꾸고 MR validation 후 Dev에 반영한다.
3. GitLab manual `cnpg-deploy`를 실행한다.

### Phase 2 — async 복제 검증

1. 정확히 1 Primary + 2 Replica가 Ready이고 서로 다른 세 node에 있는지 확인한다.
2. `kubectl cnpg status saddallar-db -n saddallar`로 replication 상태와 catch-up을 확인한다. 안정적으로 따라잡기 전에는 다음 단계로 가지 않는다.

### Phase 3 — `ha-sync`

1. active profile을 `ha-async`에서 `ha-sync`로 바꾸고 검증 후 Dev에 반영한다.
2. manual `cnpg-deploy`를 실행하고 synchronous replication 및 failover quorum 동작을 확인한다.

### Phase 4 — 실험

1. 위 baseline 확인 이후 [HA 실험 runbook](../../../docs/runbooks/ha-experiment.md)에 따라 실험한다(DEPLOY_FREEZE, switchover ops task, 기록 템플릿). k6 부하와 장애 주입 ops task는 후속 작업이다.

## HA → Single 축소

1. `ha-sync`에서 바로 `single`로 가지 않는다. 먼저 active profile을 `ha-async`로 바꾸고 deploy한다.
2. synchronous 설정이 제거되고 write가 정상인지 확인한다.
3. designated node를 확인한다. label이 정확히 하나인지도 확인한다.

   ```bash
   kubectl get nodes -l database-single=primary -o wide
   SINGLE_NODE=$(kubectl get nodes -l database=postgres,database-single=primary \
     -o jsonpath='{.items[0].metadata.name}')
   ```

4. current primary의 Pod/node를 확인한다.

   ```bash
   kubectl -n saddallar get pods \
     -l cnpg.io/cluster=saddallar-db,cnpg.io/podRole=instance,cnpg.io/instanceRole=primary \
     -o wide
   ```

5. primary가 designated node가 아니라면, designated node에서 실행 중인 CNPG **replica instance Pod**를 찾는다. 출력의 `cnpg.io/instanceRole`이 `replica`인지 확인한다. `<TARGET_INSTANCE>`에는 Kubernetes node 이름이 아니라 그 Pod의 이름(예: `saddallar-db-2`)을 넣는다.

   ```bash
   kubectl -n saddallar get pods \
     -l cnpg.io/cluster=saddallar-db,cnpg.io/podRole=instance \
     --field-selector "spec.nodeName=${SINGLE_NODE}" \
     -L cnpg.io/instanceRole -o wide
   kubectl cnpg status saddallar-db -n saddallar
   kubectl cnpg -n saddallar promote saddallar-db <TARGET_INSTANCE>
   ```

   `kubectl cnpg status`에서 target이 **Ready인 replica**이고 replication이 정상적으로 따라잡은 상태인지 확인한다. 복제가 catch-up되지 않았거나 상태가 불명확하면 promote하지 말고 원인을 먼저 해소한다. 이후에만 운영자가 검토 후 controlled switchover를 수행한다. CI deploy는 primary 변경을 수행하지 않는다.

6. primary Pod를 다시 조회해 `NODE`가 `${SINGLE_NODE}`와 같은지, primary가 Ready인지 확인한다. 다르면 `single` profile로 진행하지 않는다.

   ```bash
   kubectl -n saddallar get pods \
     -l cnpg.io/cluster=saddallar-db,cnpg.io/podRole=instance,cnpg.io/instanceRole=primary \
     -o wide
   ```
7. active profile을 `ha-async`에서 `single`로 변경하고 검증을 통과시킨 뒤 Dev에 반영한다.
8. manual `cnpg-deploy`를 실행한다.
9. instance가 정확히 1개이고 Ready/primary이며 designated node에 있는지 확인하고, active Pod의 PVC가 Bound인지 확인한다.
10. 애플리케이션 DB read/write가 정상인지 확인한다.
11. 위 확인이 모두 끝난 뒤에만 다른 DB worker EC2 두 대를 종료한다.

`single → ha-sync` 및 `ha-sync → single` 직접 전환은 지원 경로가 아니다. Deploy script는 두 direct transition을 거부한다. single 전환 중 label 중복/누락, designated node의 NotReady/unschedulable 상태, primary가 designated node가 아닌 경우에도 apply 전에 거부한다.

## Single node 장애 시 동작

예를 들어 `app-01`이 `database-single=primary` designated node이고 `app-01`은 OFF, `app-02`는 ON, `app-03`은 OFF인 경우에도 PostgreSQL을 app-02로 자동 fallback하지 않는다. single profile의 node selector가 app-01만 허용하며 deploy preflight도 designated node가 Ready/schedulable이 아니면 중단한다. 이는 `local-path` 데이터가 다른 node로 자동 이동하지 않는 조건에서 의도한 fail-closed 동작이다. designated node와 기존 local PV를 복구/기동해야 한다. single은 HA가 아니며 다른 worker를 켜는 것만으로 DB가 복구되는 구조가 아니다. 긴급 복구나 backup/PITR 구현은 이 runbook 범위에 포함되지 않는다.

## 운영 확인 명령

```bash
# Cluster desired/observed state
kubectl -n saddallar get cluster saddallar-db -o yaml

# Active PostgreSQL instances, roles and nodes
kubectl -n saddallar get pods \
  -l cnpg.io/cluster=saddallar-db,cnpg.io/podRole=instance \
  -L cnpg.io/instanceRole -o wide

# PVC 총 개수는 active instance 수의 기준으로 사용하지 않는다.
# 현재 active Pod가 참조하는 PVC와 별도 PVC 상태를 구분해 확인한다.
kubectl -n saddallar get pvc -l cnpg.io/cluster=saddallar-db -o wide

# Optional, if kubectl cnpg plugin is installed: replication/catch-up details
kubectl cnpg status saddallar-db -n saddallar

# The one instance selected for single mode must be the designated always-on node
kubectl get nodes -l database=postgres,database-single=primary -o wide
```

PVC 총 개수를 active instance 수와 동일하다고 가정하지 않는다. Deploy 검증은 각 active instance Pod가 참조하는 PVC가 Bound인지 확인하고 전체 PVC 수로 성공/실패를 판정하지 않는다. scale-down 이후 남는 PVC가 있다면 실제 참조 여부와 데이터 보존 정책을 확인하기 전까지 임의로 제거하지 않는다.

## Storage 및 durability 주의

- `single`은 HA가 아니다. 유일한 PostgreSQL instance가 있는 node가 종료되면 DB를 사용할 수 없게 될 수 있다.
- `local-path` 데이터는 해당 로컬 PV/node 배치에 종속된다. Pod scheduling label만으로 데이터를 다른 node로 이동하지 않는다.
- 다른 EC2를 종료하기 전에 sole instance가 항상 켜둘 DB node에서 Ready이고 active PVC가 Bound인지 반드시 확인한다.
- HA replica는 backup이 아니다. 이 구성에는 S3 backup/PITR이 포함되지 않는다.
- `ha-sync`의 `dataDurability: required`는 synchronous replica가 부족할 때 write availability를 제한할 수 있다. failover quorum도 불충분한 quorum일 때 자동 promotion을 막을 수 있다. 실험 전에 이 동작을 이해하고 검증한다.
