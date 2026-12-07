# Runbook: runtime EC2 전체 중지 / 시작

대상: runtime k3s(`4dollar-k3s-cp`, app-01~03)를 장기간 끄고 다시 켤 때. CNPG PVC는 `local-path`(node 로컬 디스크)이므로 **EC2를 terminate하면 DB 데이터가 사라진다.** 반드시 **중지(stop)**만 한다.

원칙: DB는 선언적 hibernation으로 먼저 깨끗이 내린다(Pod 제거, PVC 유지). 다시 켤 때는 node가 준비된 뒤 resume하고 검증한다. hibernation 중에는 `cnpg-deploy`, `database-migrate` preflight, `db-schema-check`, `cnpg-verify`, `schema-verify`가 모두 `OPS_TASK=cnpg-resume`을 안내하며 실패한다(의도된 fail-closed).

## 중지

1. 앱 profile을 줄일 계획이면 먼저 한다([runtime-deploy-operation.md](../runtime-deploy-operation.md) "서버 종료 전 절차").
2. 실행 중이거나 대기 중인 Dev pipeline, 특히 DB job(`saddallar-db-migration` resource group)이 없는지 확인한다. 필요하면 `DEPLOY_FREEZE=true`를 켠다.
3. Dev **Run pipeline** → `OPS_TASK=cnpg-hibernate` → `cnpg-hibernate` 실행.
   - job: live verifier PASS 확인 → `cnpg.io/hibernation=on` → condition True, instance Pod 0개, PVC 유지될 때까지 대기.
   - 결과: `RESULT: action=on, preflight=OK, annotate=OK, wait=OK`.
   - 중단 기준: preflight FAIL(클러스터가 건강하지 않음). 이 상태로 EC2를 끄지 말고 원인부터 본다. `wait=FAIL`이면 자동 원복은 없다. Pod와 PVC 상태를 확인한다.
4. 읽기 전용 확인:

   ```bash
   kubectl -n saddallar get cluster saddallar-db -o jsonpath='{.metadata.annotations.cnpg\.io/hibernation}{"\n"}'
   kubectl -n saddallar get pods -l cnpg.io/cluster=saddallar-db
   kubectl -n saddallar get pvc -l cnpg.io/cluster=saddallar-db
   ```

   기대값: `on`, instance Pod 없음, PVC `Bound` 유지.
5. EC2 콘솔 또는 CLI에서 **Stop**한다(Terminate 아님). worker(app-01~03)를 먼저, control plane(`4dollar-k3s-cp`)을 마지막에 멈춘다.

## 시작

1. control plane을 먼저, 이어서 worker를 **Start**한다.
2. node 확인:

   ```bash
   kubectl get nodes -L database,database-single
   ```

   live profile에 필요한 node가 Ready여야 한다: single이면 `database-single=primary` node, HA면 `database=postgres` node 3대.
3. Dev **Run pipeline** → `OPS_TASK=cnpg-resume` → `cnpg-resume` 실행.
   - job: hibernation 상태 확인 → live profile 기준 DB node preflight → annotation 제거 → live verifier 연속 3회 PASS까지 대기(최대 20분).
   - 결과: `RESULT: action=off, preflight=OK, annotate=OK, wait=OK`.
   - 중단 기준: node preflight FAIL이면 아무것도 바뀌지 않았다. node를 준비하고 다시 실행한다. `wait=FAIL`이면 자동 재-hibernate는 없다. 진단 번들을 보고 [cnpg-deploy-failure runbook](cnpg-deploy-failure.md)으로 간다.
4. `OPS_TASK=cnpg-verify`, `OPS_TASK=schema-verify`를 실행해 기준선을 확인한다.
5. 앱 Pod가 DB 재연결 후 Ready인지 확인한다. 필요하면 `OPS_TARGET=<component>` reconcile로 HEAD에 맞춘다(오래된 pipeline의 deploy를 순서대로 재실행하지 않는다).
6. freeze를 켰다면 끈다.
