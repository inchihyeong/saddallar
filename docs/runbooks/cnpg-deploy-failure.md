# Runbook: CNPG deploy/verify 실패

`cnpg-deploy`는 apply 뒤 runtime verifier가 연속 3회 통과해야 성공한다. 실패하면 **자동 rollback이나 자동 교정은 없다.** job은 failed로 남고, 판단은 사람이 한다.

## 1. 어디서 실패했는지 확인

job 로그의 마지막 줄을 본다.

```text
RESULT: preflight=OK, apply=OK, converge=OK, semantic=FAIL(pg.sync_state,failover_quorum.status), replication_mode=FAIL(sync: not applied at runtime: pg.sync_state,failover_quorum.status)
```

`replication_mode`는 runtime의 동기/비동기 모드가 목표 profile과 맞는지만 따로 보여 주는 요약이다. 성공 여부를 바꾸지는 않는다. 수렴에 실패한 경우에도 판정을 1회 실행해 `semantic`과 `replication_mode`를 채운다(`semantic=PASS(report-only)`여도 job은 실패).

| 실패 단계 | 의미 | 클러스터 변경 여부 |
| --- | --- | --- |
| (RESULT 줄 없이) `Latest desired-state guard: cnpg-deploy is outdated` | 이 pipeline 이후 Dev에 CNPG desired state를 바꾼 commit이 있음. 바뀐 파일이 출력된다 | 변경 없음. 최신 Dev pipeline의 `cnpg-deploy`를 사용 |
| `preflight=FAIL(job-timeout-budget)` | 최악의 경우 필요한 시간이 남은 job timeout보다 김. 로그에 필요한 값, 남은 값, 조정 위치가 나온다 | 변경 없음. 프로젝트 Timeout과 runner Maximum job timeout을 올린 뒤 재실행 |
| `preflight=FAIL` | 권한, context, 금지된 전환, node 조건, 모니터링 Secret 누락 | 변경 없음 |
| `apply=FAIL` | server dry-run 또는 apply 거부 | 대체로 변경 없음 |
| `converge=FAIL` | 기한 안에 Cluster spec 반영 + Pod Running/Ready가 안 됨. 이어서 판정 1회 결과가 `semantic`/`replication_mode`에 나온다 | spec은 적용됨 |
| `semantic=FAIL(...)` | Pod는 떠 있지만 PostgreSQL runtime이 목표 profile과 다름 | spec은 적용됨 |

## 2. 진단 번들 확인

job artifact `cnpg-verify-report/`에 다음이 있다. Secret 값은 포함하지 않는다.

- `round-N-report.json`: 회차별 gate 결과
- `diagnostics/cluster-status.json`: phase, conditions, currentPrimary/targetPrimary, instancesStatus, managedRolesStatus
- `diagnostics/pods.json`: Pod별 role, node, Ready
- `diagnostics/postgres-runtime.json`: `synchronous_standby_names` runtime 값과 `source`/`sourcefile`, metadata, `pg_conf_load_time`, `pending_restart`, `pg_stat_replication`
- `diagnostics/failover-quorum-status.json`
- `diagnostics/events.txt`, `diagnostics/instance-manager-<pod>.log`(ERROR 줄만)

`pg_file_settings`는 모니터링 계정(`pg_monitor`)으로 읽을 수 없다. 파일은 갱신됐는데 runtime에 반영되지 않았는지는 아래 신호로 판단한다: runtime 값이 비어 있고 `source = default`, metadata가 `null`(42704), `pg_conf_load_time`이 변경 시각보다 이전.

## 3. gate별 해석

| 실패 gate | 흔한 원인 | 사람이 검토할 선택지 |
| --- | --- | --- |
| `pg.synchronous_standby_names`, `…_source`, `pg.sync_metadata`, `failover_quorum.status`가 함께 실패 | 설정 파일이 갱신됐는데 reload되지 않음([2026-09-24 사고](../incidents/2026-09-24-cnpg-ha-sync-not-reloaded.md)) | instance-manager 로그를 확인한 뒤 primary에서 수동 reload, 또는 Git revert |
| `pg.sync_state`만 실패 | standby가 아직 catch-up 중이거나 끊김 | `pg_stat_replication`의 lag과 state 확인 후 기다리거나 원인 해소 |
| `pg.replication_set` | replica 누락, 추가 walsender(basebackup 등) 존재 | replica Pod와 로그 확인 |
| `cluster.primary_consistent` | switchover/failover 진행 중, 또는 status와 실제 Pod 불일치 | operator 로그 확인. 끝날 때까지 추가 변경 금지 |
| `cluster.spec_profile` | apply 결과가 목표 profile이 아님 | 수동으로 바뀐 live spec이 있는지 확인. Git이 기준 |
| `pg.collect` | 검증 Job 실패(Secret, 네트워크, 권한) | Job events 확인. 모니터링 Secret과 role 반영 상태 확인(CNPG README) |

## 4. 교정할지 revert할지 결정

1. **교정**: 원인이 명확하고 조치가 되돌릴 수 있는 것일 때(예: reload 누락). 운영자가 직접 수행하고, 무엇을 언제 했는지 MR이나 이슈에 기록한다. live spec을 `kubectl edit`/`patch`로 바꾸지 않는다.
2. **Git revert**: 원인이 불명확하거나 교정이 위험할 때. 이전 profile로 되돌리는 MR을 만들고, 검증을 통과시킨 뒤 `cnpg-deploy`를 다시 실행한다.

## 5. 교정 후 재검증 (재적용 없음)

1. Dev 브랜치에서 **Run pipeline**을 실행하고 변수 `OPS_TASK=cnpg-verify`를 넣는다.
2. 생성된 pipeline에는 manual `cnpg-verify` job 하나만 생긴다(`workflow:rules`와 job rule로 보장, `test-ci-pipeline-scenarios.py`). 이 job을 실행한다.
3. `cnpg-verify`는 live Cluster spec에서 도출한 profile 기준으로 검증하고, DB `resource_group`을 공유해 migrate/deploy와 겹치지 않는다. 통과해야 복구 완료로 본다.

## 6. 긴급: ha-sync + `dataDurability: required`에서 쓰기가 멈춤

`dataDurability: required`에서는 sync 가능한 standby가 없으면 commit이 무기한 대기한다.

**증상:** 애플리케이션 쓰기 timeout, `pg_stat_activity.wait_event = 'SyncRep'`인 backend 증가, `pg_stat_replication`에 `streaming` + `quorum`인 standby가 없음.

### 6.1 먼저 판단할 것

1. **어느 node가 죽었는지 확인한다.**
   - **replica가 있던 node** → 6.2의 강등 경로를 쓸 수 있다.
   - **primary가 있던 node** → 6.5. 강등 경로는 preflight에서 거부된다.
2. standby가 곧 돌아오는지(Pod 재시작, 일시적 네트워크) 본다. 돌아오면 대기 중이던 commit이 풀린다.
3. 쓰기 중단이 서비스 허용 한도(팀이 정한 값, 예: 5분)를 넘거나 복구 시점이 불명확하면 6.2로 간다.

### 6.2 강등: ha-sync → ha-async revert MR → `cnpg-deploy`

1. `environments/dev/kustomization.yaml`을 `../../overlays/ha-async`로 되돌리는 MR을 만들고, 검증을 통과시킨 뒤 Dev에 반영한다. CNPG 변경만 들어 있어야 한다. Flyway 변경이 섞이면 `db-change-guard`가 막는다.
2. manual `cnpg-deploy`를 실행한다. 이 전환은 **live가 정확히 ha-sync이고 desired가 정확히 ha-async(instances 동일)**일 때만 DB node 수 조건이 면제된다(`cnpg_profiles.is_sync_demotion`). 로그에 `EMERGENCY SYNC DEMOTION (ha-sync -> ha-async)`가 찍힌다.
3. 면제 대상이어도 계속 확인하는 것: Cluster CR 존재, 금지된 전환 규칙, **primary Pod가 정확히 1개이고 Running/Ready**, job timeout 예산.

### 6.3 예상 결과와 확인

node가 죽은 상태에서는 topology gate가 FAIL이 정상이므로 **job은 실패로 끝난다.** 강등 경로라는 이유로 gate를 완화하지 않는다. 판단 기준은 `replication_mode`다.

```text
RESULT: preflight=OK, apply=OK, converge=FAIL, semantic=FAIL(cluster.ready_condition,cluster.ready_instances,pods.topology,pg.replication_set), replication_mode=PASS(async)
```

- **`replication_mode=PASS(async)`**: 동기 복제 해제가 runtime에 반영됐다(`synchronous_standby_names` 빈 값, 남은 replica의 `sync_state=async`). SyncRep에서 대기하던 commit도 풀려야 한다. 쓰기가 재개됐는지 애플리케이션에서 확인한다. node를 복구한 뒤 `cnpg-verify`로 전체 PASS를 확인하고, 필요하면 ha-sync 재적용을 별도 MR로 진행한다.
- **`replication_mode=FAIL(async: not applied at runtime: …)`**: spec은 ha-async인데 runtime은 여전히 sync다. [2026-09-24 reload 사고](../incidents/2026-09-24-cnpg-ha-sync-not-reloaded.md)와 같은 형태다. 아래 증거를 모은 뒤 사람이 교정 여부를 판단한다. **교정은 CI에 자동화하지 않는다.**

**증거 수집** (artifact `cnpg-verify-report/`와 수동 조회):

- `diagnostics/postgres-runtime.json`: runtime `synchronous_standby_names`, `source`/`sourcefile`, `pg_conf_load_time`, `pg_stat_replication`의 `sync_state`
- `diagnostics/cluster-status.json`: `spec.postgresql.synchronous`가 사라졌는지, `phase`, `instancesStatus`
- `diagnostics/instance-manager-<primary>.log`: reload/설정 적용 오류(42704 등)
- 적용 시각(job 로그의 apply 시각)과 `pg_conf_load_time` 비교: load time이 apply보다 이전이면 reload가 일어나지 않은 것이다.
- `pg_stat_activity`에서 `wait_event = 'SyncRep'`인 backend 수

**사람이 판단할 교정 선택지:**

1. 원인이 reload 누락으로 보이면, 운영자가 primary에서 `SELECT pg_reload_conf()`를 실행한다(superuser 접근, 이력 기록 필수). 이후 `cnpg-verify`(`OPS_TASK=cnpg-verify`)로 `REPLICATION-MODE: PASS(async)`를 확인한다.
2. 원인이 불명확하면 operator 로그와 instance-manager 로그를 먼저 확보하고, 추가 변경 없이 대기할지 판단한다.
3. SyncRep에서 대기 중인 backend는 `statement_timeout`으로 풀리지 않는다. sync 조건이 해소되거나 명시적으로 cancel해야 풀린다.

### 6.4 migration 중 쓰기가 멈춤: SyncRep 대기 backend와 남은 DDL lock

`database-migrate`는 job 전체 15분, Flyway Job은 `activeDeadlineSeconds: 240`으로 제한된다. 그러나 ha-sync + `dataDurability: required`에서 migration 도중 sync standby가 사라지면, Flyway Pod가 제한 시간에 죽어도 **PostgreSQL 쪽 backend는 `SyncRep` 대기로 남는다.** client가 끊겨도, `statement_timeout`이 지나도 풀리지 않는다([사고 기록의 실험](../incidents/2026-09-24-cnpg-ha-sync-not-reloaded.md)). 이 backend가 migration의 DDL lock(`AccessExclusiveLock` 등)을 쥐고 있으면 애플리케이션 쿼리까지 막힌다.

**확인** (운영자, primary에서 superuser로. 예: `kubectl cnpg psql saddallar-db -n saddallar`):

```sql
-- SyncRep에서 대기 중인 backend
SELECT pid, usename, application_name, now() - query_start AS waiting, left(query, 80) AS query
FROM pg_stat_activity WHERE wait_event = 'SyncRep';

-- 그 backend들이 쥔 lock
SELECT l.pid, l.locktype, l.mode, l.granted, c.relname
FROM pg_locks l LEFT JOIN pg_class c ON c.oid = l.relation
WHERE l.pid IN (SELECT pid FROM pg_stat_activity WHERE wait_event = 'SyncRep');

-- 그 lock 때문에 막힌 세션
SELECT pid, pg_blocking_pids(pid) AS blocked_by, left(query, 80) AS query
FROM pg_stat_activity WHERE cardinality(pg_blocking_pids(pid)) > 0;
```

**판단과 조치** (사람이 결정한다. CI는 하지 않는다):

1. 먼저 standby 복구나 6.2의 강등이 가능한지 본다. sync 조건이 해소되면 대기는 자연히 풀린다.
2. 기다릴 수 없으면 해당 pid에 `SELECT pg_cancel_backend(<pid>);`를 실행한다. PostgreSQL은 "canceling wait for synchronous replication … the transaction has already committed locally" 경고를 낸다. **즉 migration은 primary에 이미 commit되어 있고**, standby에는 아직 동기적으로 전달되지 않은 상태다.
3. cancel한 뒤에는 `flyway_schema_history`에서 해당 버전의 `success` 여부를 확인한다. 이미 적용된 migration을 다시 적용하려 하지 않는다. 다음 `database-migrate`는 Flyway가 이력을 보고 판단한다.
4. `pg_cancel_backend`로 풀리지 않을 때만 `pg_terminate_backend(<pid>)`를 검토한다. 어떤 pid에 무엇을 했는지 기록을 남긴다.

### 6.5 primary가 있던 node가 죽은 경우: break-glass 미정

failover quorum이 켜진 ha-sync에서 primary의 node가 죽으면, CNPG가 quorum 부족으로 promotion을 막을 수 있다. 그러면 Ready primary가 없으므로 6.2의 강등 경로도 preflight에서 거부된다(primary Running/Ready 조건). **이 경우의 break-glass 절차(누가, 어떤 수단으로 promotion 또는 설정 변경을 하고, 사후에 Git을 어떻게 맞추는지)는 정해지지 않았다.** 팀이 결정해서 이 문서에 추가해야 한다. 정해지기 전에는 node 복구를 우선하고, 임의로 live spec을 수정하지 않는다.

## 7. 밀린 migration 때문에 app 배포가 막혔을 때 (`db-schema-check` 실패)

`backend-deploy`와 `mcp-deploy`는 read-only job `db-schema-check`가 통과해야 실행된다. 이 job은 live `flyway_schema_history`(성공한 versioned migration)가 `database/migrations`와 정확히 같은지 확인한다. 아무것도 바꾸지 않는다.

### 7.1 `FAIL[missing]`: DB가 repo보다 뒤처짐

로그에 DB에 없는 버전과 파일명이 나온다. 예:

```text
FAIL[missing]: the database is missing 1 migration(s) from the repository: 202609251200 (V202609251200__...sql)
  Run database-migrate in the pipeline that contains these migrations first, then retry this job.
```

1. 그 migration을 **처음 포함한 Dev pipeline**을 찾는다(`git log --format='%h %s' -- database/migrations/<파일>`). 그 pipeline의 manual `database-migrate`를 실행한다. 그보다 최신 pipeline이 같은 migration을 포함하고 있다면 최신 것을 쓴다. 최신 desired state guard가 옛 pipeline의 migrate를 막을 수 있기 때문이다.
2. `database-migrate`는 사후 검사(`migrate-postcheck`)까지 통과해야 성공이다.
3. 막혔던 pipeline의 `db-schema-check`를 **retry**하고, 통과하면 `backend-deploy`/`mcp-deploy`를 진행한다.
4. 같은 pipeline에 migration 변경이 함께 있으면 `db-schema-check`가 `database-migrate`를 기다리므로 이 절차가 필요 없다. manual `database-migrate`를 먼저 실행하면 된다.

### 7.2 `FAIL[ahead]`: DB가 repo보다 앞섬

repo에 없는 버전이 DB에 적용돼 있다. 배포하려는 commit이 live schema보다 오래됐거나, migration 파일이 삭제되거나 이름이 바뀐 경우다.

- 이 commit을 배포하지 않는다. 최신 Dev인지, migration을 revert한 커밋이 있는지 확인한다.
- 적용된 migration은 되돌리지 않는다. forward-only 원칙에 따라 새 migration으로 정리할지, 파일을 복원할지 사람이 결정한다.

### 7.3 `FAIL[failed-rows]`, `FAIL[unreadable]`, `FAIL[not-primary]`

- `failed-rows`: `success=false` 행이 있다. `flyway_schema_history`와 해당 migration을 확인하고, 새 migration이나 검토를 거친 `flyway repair`로 해결한다. CI는 repair하지 않는다.
- `unreadable`, 그리고 `permission denied`가 보이는 경우: `saddallar_monitor`에게 `flyway_schema_history` SELECT 권한이 아직 없다. `V202609251200__grant_monitor_read_flyway_history.sql`을 포함한 pipeline의 `database-migrate`를 먼저 실행한다. 권한을 수동으로 넓히지 않는다.
- `unreadable`(그 밖의 원인): collector Job, Secret `saddallar-db-monitor`, 네트워크를 확인한다(5절의 `cnpg-verify`와 같은 경로).
- `not-primary`: `-rw` Service가 primary로 연결되지 않았다. switchover/failover가 진행 중인지 확인한다(3절 `cluster.primary_consistent`).

