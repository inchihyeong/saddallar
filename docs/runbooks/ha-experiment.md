# Runbook: HA 실험 (freeze → profile 전환 → 실험 → 원복)

대상: Dev runtime의 `saddallar-db`(CNPG)와 앱 profile(`k3s/ACTIVE_PROFILE`). 실험 중 일반 배포가 끼어들지 않게 하고, 모든 조작이 GitLab 이력과 artifact에 남게 한다.

원칙:

- desired state는 Git으로만 바꾼다(profile 전환 = MR). live `kubectl edit/patch`는 하지 않는다.
- 운영 조작은 Dev **Run pipeline**의 `OPS_TASK`로만 한다. 한 pipeline에는 한 흐름만 생긴다.
- 자동화는 관찰하고 멈출 뿐이다. 되돌리기(switchover 원복, revert MR)는 사람이 결정한다.
- 각 단계의 **중단 기준**에 걸리면 다음 단계로 가지 않는다. 원인을 기록하고 [cnpg-deploy-failure runbook](cnpg-deploy-failure.md)으로 간다.

## 0. 허용되는 profile 조합

`ci-policy-check`와 `cnpg-validate`가 `k3s/runtime/scripts/check-profile-combo.py`로 검사한다(Phase 6 D9).

| 앱 \ DB | single | ha-async | ha-sync |
| --- | --- | --- | --- |
| low-cost | OK | OK | OK |
| ha | WARNING(실패 아님) | OK | OK |

`ha × single`은 앱만 이중화되고 DB는 단일 장애점으로 남는 조합이다. pipeline은 통과하지만 로그에 `PROFILE-COMBO: WARNING`이 찍힌다. 알 수 없는 값이면 실패한다.

## 1. 준비

1. 실험 로그 파일을 만든다(아래 [템플릿](#실험-기록-템플릿)). 이후 모든 pipeline URL과 시각을 여기에 적는다.
2. **DEPLOY_FREEZE 켜기**(project CI/CD Variable):

   ```bash
   glab variable set DEPLOY_FREEZE true    # 이미 있으면: glab variable update DEPLOY_FREEZE true
   glab variable get DEPLOY_FREEZE
   ```

   이후 생성되는 Dev push pipeline에서 auto 배포(backend/agent/mcp/redis/database-migrate)가 manual로 바뀌고 `freeze-notice`가 경고로 표시된다. 이미 만들어진 pipeline에는 적용되지 않으므로 **실행 중이거나 대기 중인 Dev pipeline이 없는지** GitLab UI에서 확인한다. ops/reconcile pipeline은 freeze와 관계없이 동작한다.
3. 기준선 확인: Dev에서 **Run pipeline** → `OPS_TASK=cnpg-verify`, 이어서 `OPS_TASK=schema-verify`.
   - 중단 기준: 둘 중 하나라도 FAIL.
4. 읽기 전용 확인(로컬 kubeconfig):

   ```bash
   kubectl get nodes -L database,database-single
   kubectl -n saddallar get cluster saddallar-db -o wide
   kubectl -n saddallar get pods -l cnpg.io/cluster=saddallar-db,cnpg.io/podRole=instance -L cnpg.io/instanceRole -o wide
   kubectl cnpg status saddallar-db -n saddallar
   ```

   - 중단 기준: 필요한 DB node(HA면 `database=postgres` 3대)가 Ready/schedulable이 아니거나, hibernation 상태(`cnpg.io/hibernation` annotation).

## 2. profile 전환 (필요할 때만)

순서: `single → ha-async → ha-sync`. `single → ha-sync` 직행은 `deploy-cnpg.sh` preflight가 거부한다.

1. `environments/dev/kustomization.yaml`의 overlay(또는 `k3s/ACTIVE_PROFILE`)를 바꾸는 MR을 만든다. MR pipeline의 `cnpg-validate`/`ci-policy-check`에서 `PROFILE-COMBO` 줄을 확인한다.
2. Dev merge 후 push pipeline에서 manual `cnpg-deploy`를 실행한다(앱 profile이면 backend/agent/mcp deploy).
3. `cnpg-deploy` 로그 마지막 줄 `RESULT: ... semantic=OK, replication_mode=PASS(...)`를 확인한다.
   - 중단 기준: RESULT에 FAIL이 하나라도 있음. 바로 [runbook](cnpg-deploy-failure.md) 1절로 간다.
4. HA로 올렸다면 replica가 따라잡을 때까지 기다린 뒤 `OPS_TASK=cnpg-verify`를 다시 실행한다.

## 3. 실험

### 3.1 계획된 switchover (`OPS_TASK=cnpg-switchover`)

1. 대상 replica를 정한다(`kubectl cnpg status`에서 Ready, ha-sync면 `quorum`).
2. Dev **Run pipeline**: `OPS_TASK=cnpg-switchover`, `OPS_TARGET_INSTANCE=saddallar-db-<n>`. 생성된 `cnpg-switchover`(manual)를 실행한다.
3. job이 하는 일: 사전 점검(대상 형식, RBAC, hibernation 아님, live verifier PASS, 대상이 Running/Ready이고 fence되지 않은 replica, ha-sync면 quorum standby) → `kubectl cnpg promote`(1.30.1 고정 플러그인) 한 번 → 새 primary가 대상과 같고 live verifier 연속 3회 PASS.
4. 결과: 마지막 줄 `RESULT: preflight=…, promote=…, verify=…`. artifact `cnpg-verify-report/`에 사전 점검 보고서(`switchover-preflight-report.json`: 당시 primary, `pg_stat_replication`), 회차별 보고서, 실패 시 진단 번들이 남는다.
   - 중단 기준: `verify=FAIL(...)`. **자동 원복은 없다.** 원래 primary로 돌아가려면 상태를 확인한 뒤 같은 task를 원래 instance로 다시 실행한다(사람의 판단).
   - ha-sync + `dataDurability: required`에서 쓰기가 멈추면 [runbook 6절](cnpg-deploy-failure.md)을 따른다.

### 3.2 부하·장애 주입

- k6 부하와 primary 장애 주입은 **이번 Phase의 ops task가 아니다**(후속 작업: `docs/ci-cd-refactor.md` Phase 6 후속). 실험 준비 때 별도로 만든다.
- 그 전에 수동으로 할 경우에도 1절의 freeze와 기준선, 아래 기록 템플릿을 지킨다.

## 4. 원복

1. 올렸던 profile을 역순으로 내린다(`ha-sync → ha-async → single`, 각 단계 MR + `cnpg-deploy`). `ha-sync → single` 직행은 하지 않는다.
2. `OPS_TASK=cnpg-verify`, `OPS_TASK=schema-verify`로 기준선과 같은지 확인한다.
3. **DEPLOY_FREEZE 끄기**:

   ```bash
   glab variable update DEPLOY_FREEZE false   # 또는: glab variable delete DEPLOY_FREEZE
   ```

   freeze 동안 manual로 생성된 앱 deploy는 자동으로 다시 실행되지 않는다. 필요한 서비스는 `OPS_TARGET=<component>` reconcile pipeline으로 HEAD에 맞춘다.

## 실험 기록 템플릿

```markdown
## <날짜> <실험 이름>
- 목적 / 가설:
- 실행자:
- 시작 상태: ACTIVE_PROFILE=, DB profile=, primary=, cnpg-verify pipeline=<URL>
- DEPLOY_FREEZE on 시각:
| 시각(UTC) | 조작 (pipeline/job URL, OPS_TASK, 변수) | 관찰 (RESULT 줄, primary, 쓰기 가능 여부) |
| --- | --- | --- |
- 종료 상태: primary=, cnpg-verify=<URL>, schema-verify=<URL>
- DEPLOY_FREEZE off 시각:
- 결과 / 예상과 다른 점 / 후속 조치:
```

job artifact(`cnpg-verify-report/`)는 2주 뒤 만료된다. 결론에 필요한 보고서는 실험 로그 옆에 따로 보관한다.
