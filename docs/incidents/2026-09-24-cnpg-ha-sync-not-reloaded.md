# 2026-09-24 CNPG ha-sync 전환 후 PostgreSQL이 async로 남음

| 항목 | 내용 |
| --- | --- |
| 대상 | `saddallar/saddallar-db` (CNPG 1.30.x, PostgreSQL 16) |
| 변경 | `ha-async` → `ha-sync` (`ad3217d feat: cnpg ha-sync 배포`, 2026-09-24 18:41 KST) |
| 영향 | CI는 성공으로 끝났지만 실제로는 동기 복제가 아니었음. 운영자가 수동 조치하기 전까지 `ANY 1` 내구성 보장 없음 |
| 상태 | 수동 조치로 정상화. root cause 미확정 |

## 증상

- `cnpg-validate`, `cnpg-deploy` 둘 다 성공. Cluster CR의 `spec.postgresql.synchronous`도 기대값과 같았다.
- PostgreSQL runtime은 async였다.

## 증거 (운영자가 수집)

- `SHOW synchronous_standby_names` = `''`, `pg_settings.source = default`
- `pg_file_settings`에는 `custom.conf`의 `ANY 1 (...)` 항목이 `applied = true`로 있었다.
- `custom.conf`의 mtime이 `pg_conf_load_time()`보다 약 20분 뒤였다. 파일은 갱신됐지만 그 뒤로 reload가 없었다는 뜻이다.
- instance-manager가 `SHOW cnpg.synchronous_standby_names_metadata`에서 `SQLSTATE 42704`(unrecognized configuration parameter)로 반복 실패했다.
- `FailoverQuorum` CR의 status가 비어 있었다.

## 수동 조치

운영자가 primary에서 `SELECT pg_reload_conf()`를 실행했다. 그 뒤 replica 전부 `sync_state = quorum`이 됐고 `FailoverQuorum` status도 정상으로 채워졌다.

## 왜 CI가 통과했나

당시 `deploy-cnpg.sh`의 사후 검증은 Cluster spec, Pod의 Ready/role/node, PVC Bound만 봤다. PostgreSQL runtime은 한 번도 조회하지 않았다. 게다가 CNPG 1.30.1에서 Cluster의 `Ready` condition은 `phase == healthy`에서만 파생되고 `observedGeneration`이 없다. 그래서 Ready만으로는 이번 변경이 반영됐는지 알 수 없다.

## 재현과 원인 분석

로컬 PostgreSQL 16.15 컨테이너에서, 클러스터와 무관하게 재현했다.

1. `custom.conf`에 CNPG와 같은 형식으로 `synchronous_standby_names = 'ANY 1 ("…-2","…-3","…-1")'`와 `cnpg.synchronous_standby_names_metadata = '{…}'`를 쓰고 **reload하지 않는다**.
2. 결과:
   - `SHOW synchronous_standby_names = ''`(source `default`)
   - superuser로 본 `pg_file_settings`는 두 항목 모두 `applied = t`
   - metadata `SHOW`는 `42704`
   - 두 standby 모두 `sync_state = async`
   - 운영 증거와 모두 일치한다.
3. `pg_reload_conf()` 후: 값이 `ANY 1 (…)`(source `configuration file`)로 바뀌고 standby 둘 다 `quorum`이 됐다.

CNPG 소스(v1.30.1)에서 확인한 사실:

- `synchronous_standby_names`와 metadata는 instance manager가 설정 파일에 함께 쓴다(`pkg/postgres/configuration.go`).
- `dataDurability: required`이면 목록에 primary를 포함한 모든 instance가 들어간다(`pkg/postgres/replication/explicit.go`).
- `FailoverQuorum` status는 primary의 instance manager가 metadata를 `SHOW`로 읽어서 채운다(`internal/management/controller/instance_sync.go`). 그래서 42704와 "status 비어 있음"은 같은 원인(파일이 로드되지 않음)에서 나온 결과다.

**미확정:** 파일이 쓰인 뒤 instance manager가 왜 reload하지 않았는지는 확인하지 못했다. 사고 당시 operator 정확한 버전(1.30.0인지 1.30.1인지)과 instance-manager 로그 전체를 확보해야 판단할 수 있다.

## Upstream 유사 사례

- [cloudnative-pg#8371](https://github.com/cloudnative-pg/cloudnative-pg/issues/8371): 1.26 → 1.27 롤링 업그레이드 중 `cnpg.synchronous_standby_names_metadata`를 모르는 이전 버전 Pod 때문에 설정이 수렴하지 않음. 1.27.1에서 수정(closed). 혼합 버전 상황이라 이번 사고와 원인이 같다고 보기 어렵다.
- [cloudnative-pg#11500](https://github.com/cloudnative-pg/cloudnative-pg/issues/11500): 동기 복제 설정이 바뀐 직후 failover quorum 검사가 캐시에 남은 오래된 `FailoverQuorum` metadata를 읽을 수 있음. open. 설정 전환 직후가 위험 구간이라는 점에서 관련이 있다.
- 이번 증상(파일은 갱신됐는데 reload 누락)과 똑같은 공개 이슈는 찾지 못했다(2026-09-24 기준 GitHub 검색).

## 후속 조치 (Phase 2.5)

- `cnpg-deploy`는 apply 후 read-only runtime verifier가 연속 3회 통과해야 성공한다.
- 이번 사고 상태는 다음 hard gate들로 FAIL이 된다: `synchronous_standby_names` 값, `pg_settings.source`가 `default`인지, `sync_state`, metadata `SHOW`, `FailoverQuorum` status.
- `pg_reload_conf()` 같은 교정 조치는 CI에 넣지 않는다. 실패로 멈추고 사람이 판단한다([runbook](../runbooks/cnpg-deploy-failure.md)).

## 쓰기 probe 검토 결과 (구현하지 않음)

sync ack를 직접 확인하는 쓰기 probe를 검토했다. PG 16.15, `ANY 1`, standby를 모두 끊은 상태에서 `pg_monitor` 계정으로 실험한 결과:

| 트랜잭션 | 결과 |
| --- | --- |
| `SELECT 1` | 즉시 완료 (대기 없음) |
| `SELECT txid_current()` | 즉시 완료 (대기 없음) |
| `CREATE TEMP TABLE` | SyncRep 대기 |
| `pg_logical_emit_message(true, …)` | SyncRep 대기 (모니터링 role로도 실행 가능) |
| `SET synchronous_commit = local` 후 temp table | 대기 우회 |

구현하지 않은 이유:

- 클라이언트 timeout으로도, 서버의 `statement_timeout`으로도 SyncRep 대기는 풀리지 않는다. backend가 계속 남아 있다가 `pg_cancel_backend`를 해야 풀린다. 쓰기가 멈춘 `dataDurability: required` 상황에서 probe를 반복하면 멈춘 backend가 쌓인다.
- cancel해도 로컬 commit은 이미 끝난 상태다.
- `sync_state = quorum`과 `state = streaming` 검사가 같은 사실을 부작용 없이 확인한다.
