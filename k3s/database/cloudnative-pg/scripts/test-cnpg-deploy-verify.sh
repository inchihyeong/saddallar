#!/usr/bin/env bash
# Offline behaviour tests for verify-cnpg-runtime.sh and the deploy-cnpg.sh
# converge/verify loop, using a fake kubectl. Never contacts a cluster.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../../.." && pwd)"
REAL_KUBECTL="$(command -v kubectl)" || { echo "kubectl (for kustomize) is required" >&2; exit 1; }
WORK="$(mktemp -d)"
trap 'rm -rf -- "${WORK}"' EXIT
CONTEXT="s15-fintech-finance-sub1/S15P21D103:runtime-dev"
failures=0

# Fixture JSON from the same builders the verdict unit tests use.
write_fixtures() {
  local dir="$1" live_profile="$2" after_profile="$3" pg_state="$4" pods_ready="$5"
  mkdir -p "${dir}"
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="${SCRIPT_DIR}" python3 - "${dir}" "${live_profile}" "${after_profile}" "${pg_state}" "${pods_ready}" <<'PY'
import json, sys
from pathlib import Path
from test_cnpg_runtime_verify import healthy, node_down, IncidentReproductionTest

out, live, after, pg_state, pods_ready = Path(sys.argv[1]), *sys.argv[2:]
before = healthy(live)
target = healthy(after)
if pg_state == "incident":
    target = IncidentReproductionTest().incident()
elif pg_state == "node-down":
    target = node_down(sync_released=True)
elif pg_state == "node-down-sync-kept":
    target = node_down(sync_released=False)
if pods_ready == "no":
    for pod in target["pods"]["items"]:
        pod["status"]["conditions"][0]["status"] = "False"
if pods_ready == "primary-down":
    for pod in target["pods"]["items"]:
        if pod["metadata"]["labels"]["cnpg.io/instanceRole"] == "primary":
            pod["status"]["conditions"][0]["status"] = "False"
(out / "cluster-before.json").write_text(json.dumps(before["cluster"]))
(out / "cluster-after.json").write_text(json.dumps(target["cluster"]))
(out / "cluster.json").write_text(json.dumps(before["cluster"]))
(out / "pods.json").write_text(json.dumps(target["pods"]))
(out / "pvcs.json").write_text(json.dumps(target["pvcs"]))
nodes = target["nodes"]
for node in nodes["items"]:
    node["status"] = {"conditions": [{"type": "Ready", "status": "True"}]}
    node["spec"] = {}
    node["metadata"]["labels"]["kubernetes.io/hostname"] = node["metadata"]["name"]
    if pods_ready == "node-down" and node["metadata"]["name"] == "app-03":
        node["status"]["conditions"][0]["status"] = "Unknown"
(out / "nodes.json").write_text(json.dumps(nodes))
(out / "fq.json").write_text(json.dumps(target["failover_quorum"]) if target["failover_quorum"] else "")
(out / "pg.json").write_text(json.dumps(target["pg"]))
PY
}

make_fake_kubectl() {
  mkdir -p "${WORK}/bin"
  cat > "${WORK}/bin/kubectl" <<EOF
#!/usr/bin/env bash
REAL_KUBECTL="${REAL_KUBECTL}"
EOF
  cat >> "${WORK}/bin/kubectl" <<'EOF'
echo "kubectl $*" >> "${FAKE_DIR}/calls.log"
args=" $* "
if [[ "$1" == "kustomize" ]]; then exec "${REAL_KUBECTL}" "$@"; fi
if [[ "$1 $2" == "config current-context" ]]; then echo "${FAKE_CONTEXT}"; exit 0; fi
case "${args}" in
  *" auth can-i "*) echo yes ;;
  *" get secret saddallar-db-monitor -o name "*) echo secret/saddallar-db-monitor ;;
  *" apply --dry-run=server "*) echo "cluster.postgresql.cnpg.io/saddallar-db configured (server dry run)" ;;
  *" apply -k "*) cp "${FAKE_DIR}/cluster-after.json" "${FAKE_DIR}/cluster.json"; echo "cluster.postgresql.cnpg.io/saddallar-db configured" ;;
  *" get cluster saddallar-db -o json "*) cat "${FAKE_DIR}/cluster.json" ;;
  *" get pods "*"instanceRole=primary"*) cat "${FAKE_DIR}/pods.json" ;;
  *" get pods "*"-o jsonpath"*) echo "saddallar-db-1" ;;
  *" get pods "*) cat "${FAKE_DIR}/pods.json" ;;
  *" get pvc "*) cat "${FAKE_DIR}/pvcs.json" ;;
  *" get nodes "*) cat "${FAKE_DIR}/nodes.json" ;;
  *" get failoverquorums.postgresql.cnpg.io "*) cat "${FAKE_DIR}/fq.json" ;;
  *" create -f "*)
    manifest="${@: -1}"
    grep -q 'image: ghcr.io/cloudnative-pg/postgresql@sha256:' "${manifest}" || exit 1
    grep -o 'name: cnpg-verify-[a-z0-9-]*' "${manifest}" | head -n 1 | cut -d' ' -f2 > "${FAKE_DIR}/job-name"
    echo created ;;
  *" get job "*) echo "1 " ;;
  *" logs job/"*)
    echo PG_COLLECT_JSON_BEGIN; cat "${FAKE_DIR}/pg.json"; echo; echo PG_COLLECT_JSON_END ;;
  *" delete job "*) echo "deleted" ;;
  *" get events "*) echo "LAST SEEN TYPE REASON" ;;
  *" logs "*) echo '{"level":"error","msg":"SQLSTATE 42704"}' ;;
  *) echo "fake kubectl: unexpected call: $*" >&2; exit 97 ;;
esac
EOF
  chmod +x "${WORK}/bin/kubectl"
}

# A copy of the repository tree the scripts derive their paths from.
make_tree() {
  local tree="$1"
  mkdir -p "${tree}/k3s/database"
  cp -r "${REPO_ROOT}/k3s/database/cloudnative-pg" "${tree}/k3s/database/"
  find "${tree}" -name __pycache__ -prune -exec rm -rf {} +
}

expect() {
  local name="$1" condition="$2"
  if eval "${condition}"; then
    echo "PASS ${name}"
  else
    echo "FAIL ${name}: ${condition}" >&2
    failures=$((failures + 1))
  fi
}

run_verify() {
  local case_dir="$1"; shift
  PATH="${WORK}/bin:${PATH}" FAKE_DIR="${case_dir}" FAKE_CONTEXT="${CONTEXT}" \
    KUBE_CONTEXT="${CONTEXT}" CI_PROJECT_DIR="${case_dir}/tree" CI_JOB_ID=4242 \
    bash "${case_dir}/tree/k3s/database/cloudnative-pg/scripts/verify-cnpg-runtime.sh" "$@" \
    > "${case_dir}/out.log" 2>&1
}

make_fake_kubectl

# ---------------------------------------------------------------- verifier
case_dir="${WORK}/verify-healthy"; write_fixtures "${case_dir}" ha-sync ha-sync ok yes
cp "${case_dir}/cluster-after.json" "${case_dir}/cluster.json"; make_tree "${case_dir}/tree"
rc=0; run_verify "${case_dir}" --expect-from=git || rc=$?
expect "verify git ha-sync healthy exits 0" '[[ ${rc} -eq 0 ]]'
expect "verify prints PASS summary" 'grep -q "^SUMMARY: PASS" "${case_dir}/out.log"'
expect "verify deletes its collector Job" 'grep -q "delete job cnpg-verify-4242" "${case_dir}/calls.log"'
expect "verify writes JSON report" '[[ -s "${case_dir}/tree/cnpg-verify-report/verify-report.json" ]]'
expect "verify never mutates" '! grep -Eq " (apply|patch|exec|edit|annotate|label|scale|rollout) " "${case_dir}/calls.log"'

case_dir="${WORK}/verify-incident"; write_fixtures "${case_dir}" ha-sync ha-sync incident yes
cp "${case_dir}/cluster-after.json" "${case_dir}/cluster.json"; make_tree "${case_dir}/tree"
rc=0; run_verify "${case_dir}" --expect-from=git || rc=$?
expect "verify incident exits non-zero" '[[ ${rc} -ne 0 ]]'
expect "verify incident names the sync gates" 'grep -q "^SUMMARY: FAIL(.*pg.synchronous_standby_names_source" "${case_dir}/out.log"'
expect "verify incident writes diagnostics" '[[ -s "${case_dir}/tree/cnpg-verify-report/diagnostics/postgres-runtime.json" ]]'
expect "diagnostics carry pg_conf_load_time" 'grep -q conf_load_time "${case_dir}/tree/cnpg-verify-report/diagnostics/postgres-runtime.json"'

# Migrate preflight case: live is ha-async while Git already targets ha-sync.
case_dir="${WORK}/verify-live"; write_fixtures "${case_dir}" ha-async ha-async ok yes
make_tree "${case_dir}/tree"
expect "tree git target is ha-sync" 'grep -q "overlays/ha-sync" "${case_dir}/tree/k3s/database/cloudnative-pg/environments/dev/kustomization.yaml"'
rc=0; run_verify "${case_dir}" --expect-from=live || rc=$?
expect "verify live ha-async passes while Git is ha-sync" '[[ ${rc} -eq 0 ]] && grep -q "profile=ha-async" "${case_dir}/out.log"'
rc=0; run_verify "${case_dir}" --expect-from=git || rc=$?
expect "same live state fails against the Git target" '[[ ${rc} -ne 0 ]] && grep -q "cluster.spec_profile" "${case_dir}/out.log"'

rc=0; run_verify "${case_dir}" || rc=$?
expect "verify without --expect-from is refused" '[[ ${rc} -eq 2 ]]'
rc=0; PATH="${WORK}/bin:${PATH}" FAKE_DIR="${case_dir}" FAKE_CONTEXT="other" KUBE_CONTEXT="${CONTEXT}" \
  CI_PROJECT_DIR="${case_dir}/tree" bash "${case_dir}/tree/k3s/database/cloudnative-pg/scripts/verify-cnpg-runtime.sh" \
  --expect-from=live > /dev/null 2>&1 || rc=$?
expect "verify refuses a mismatched kubectl context" '[[ ${rc} -ne 0 ]]'

# ------------------------------------------------------------- deploy loop
# The deploy copy runs a scripted fake verifier that replays PASS/FAIL rounds.
run_deploy() {
  local case_dir="$1" sequence="$2"; shift 2
  printf '%s\n' ${sequence} > "${case_dir}/sequence"
  cat > "${case_dir}/tree/k3s/database/cloudnative-pg/scripts/verify-cnpg-runtime.sh" <<'EOF'
#!/usr/bin/env bash
echo "verifier $*" >> "${FAKE_DIR}/verifier.log"
[[ " $* " == *" --diagnostics-only "* ]] && { echo diagnostics; exit 0; }
[[ " $* " == *" --expect-from=git "* ]] || { echo "SUMMARY: FAIL(wrong expectation)"; exit 1; }
next="$(head -n 1 "${FAKE_DIR}/sequence")"; sed -i '1d' "${FAKE_DIR}/sequence"
case "${next}" in
  P) echo "REPLICATION-MODE: PASS(sync)"; echo "SUMMARY: PASS"; exit 0 ;;
  E) echo "boom"; exit 1 ;;
  D) echo "REPLICATION-MODE: PASS(async)"
     echo "SUMMARY: FAIL(cluster.ready_condition,cluster.ready_instances,pods.topology,pg.replication_set)"; exit 1 ;;
  *) echo "REPLICATION-MODE: FAIL(sync: not applied at runtime: pg.sync_state,failover_quorum.status)"
     echo "SUMMARY: FAIL(pg.sync_state,failover_quorum.status)"; exit 1 ;;
esac
EOF
  # The CI job running this test has its own CI/CI_JOB_* values; scrub them so
  # every case states its timeout inputs explicitly. LOCAL_TIMEOUT="" omits
  # the local timeout variable entirely.
  local -a timeout_env=()
  if [[ -n "${LOCAL_TIMEOUT-3600}" ]]; then
    timeout_env=(CNPG_LOCAL_JOB_TIMEOUT_SECONDS="${LOCAL_TIMEOUT-3600}")
  fi
  env -u CI -u CI_JOB_TIMEOUT -u CI_JOB_STARTED_AT -u CNPG_LOCAL_JOB_TIMEOUT_SECONDS \
    PATH="${WORK}/bin:${PATH}" FAKE_DIR="${case_dir}" FAKE_CONTEXT="${CONTEXT}" \
    KUBE_CONTEXT="${CONTEXT}" KUBE_NAMESPACE=saddallar CI_PROJECT_DIR="${case_dir}/tree" \
    CNPG_POLL_INTERVAL_SECONDS=1 CNPG_CONVERGE_CONFIG_SECONDS=3 CNPG_CONVERGE_TOPOLOGY_SECONDS=7 \
    CNPG_SEMANTIC_SECONDS="${SEMANTIC:-12}" "${timeout_env[@]}" "$@" \
    bash "${case_dir}/tree/k3s/database/cloudnative-pg/scripts/deploy-cnpg.sh" > "${case_dir}/out.log" 2>&1
}
rounds() { grep -c -- "--expect-from=git" "$1/verifier.log" || true; }
last_line() { tail -n 1 "$1/out.log"; }

new_deploy_case() {
  local name="$1" live="$2" after="$3" ready="$4" pg="${5:-ok}"
  case_dir="${WORK}/deploy-${name}"
  write_fixtures "${case_dir}" "${live}" "${after}" "${pg}" "${ready}"
  make_tree "${case_dir}/tree"
  : > "${case_dir}/verifier.log"
}

new_deploy_case three-passes ha-async ha-sync yes
rc=0; run_deploy "${case_dir}" "P P P" || rc=$?
expect "deploy succeeds after 3 consecutive passes" '[[ ${rc} -eq 0 && $(rounds "${case_dir}") -eq 3 ]]'
expect "deploy RESULT line is last and all OK" '[[ "$(last_line "${case_dir}")" == "RESULT: preflight=OK, apply=OK, converge=OK, semantic=OK, replication_mode=PASS(sync)" ]]'
expect "deploy used the configuration deadline" 'grep -q "transition=configuration, converge deadline=3s" "${case_dir}/out.log"'
expect "deploy ran server dry-run before apply" '[[ $(grep -n "apply --dry-run=server" "${case_dir}/calls.log" | cut -d: -f1) -lt $(grep -n " apply -k " "${case_dir}/calls.log" | cut -d: -f1) ]]'
expect "deploy prints collapsible sections" 'grep -q "section_start:[0-9]*:cnpg_verify" "${case_dir}/out.log"'

new_deploy_case reset ha-async ha-sync yes
rc=0; run_deploy "${case_dir}" "P P F P P P" || rc=$?
expect "one failure resets the streak (6 rounds)" '[[ ${rc} -eq 0 && $(rounds "${case_dir}") -eq 6 ]]'
expect "reset is reported" 'grep -q "verify round 3: FAIL(pg.sync_state,failover_quorum.status) (streak reset)" "${case_dir}/out.log"'

new_deploy_case semantic-deadline ha-async ha-sync yes
rc=0; SEMANTIC=4 run_deploy "${case_dir}" "P P F F F F F F F F" || rc=$?
expect "semantic deadline exits non-zero" '[[ ${rc} -ne 0 ]]'
expect "semantic failure RESULT names the gates" '[[ "$(last_line "${case_dir}")" == "RESULT: preflight=OK, apply=OK, converge=OK, semantic=FAIL(pg.sync_state,failover_quorum.status), replication_mode=FAIL(sync: not applied at runtime: pg.sync_state,failover_quorum.status)" ]]'
expect "semantic failure collects diagnostics" 'grep -q -- "--diagnostics-only" "${case_dir}/verifier.log"'

new_deploy_case two-then-deadline ha-async ha-sync yes
rc=0; SEMANTIC=3 run_deploy "${case_dir}" "P P F F F F" || rc=$?
expect "two passes are not enough" '[[ ${rc} -ne 0 ]]'

new_deploy_case verifier-error ha-async ha-sync yes
rc=0; SEMANTIC=3 run_deploy "${case_dir}" "E E E E E E" || rc=$?
expect "verifier error is a failure, not a warning" '[[ ${rc} -ne 0 ]] && last_line "${case_dir}" | grep -q "semantic=FAIL(verifier error: boom)"'

new_deploy_case converge-deadline ha-async ha-sync no
rc=0; run_deploy "${case_dir}" "P P P" || rc=$?
expect "converge deadline exits non-zero" '[[ ${rc} -ne 0 ]]'
expect "converge failure RESULT keeps converge=FAIL with a report-only verdict" '[[ "$(last_line "${case_dir}")" == "RESULT: preflight=OK, apply=OK, converge=FAIL, semantic=PASS(report-only), replication_mode=PASS(sync)" ]]'
expect "converge failure runs exactly one report round, then diagnostics" '[[ $(rounds "${case_dir}") -eq 1 ]] && grep -q -- "--label=after-converge-failure" "${case_dir}/verifier.log" && grep -q -- "--diagnostics-only" "${case_dir}/verifier.log"'

new_deploy_case topology single ha-async yes
sed -i 's|overlays/ha-sync|overlays/ha-async|' "${case_dir}/tree/k3s/database/cloudnative-pg/environments/dev/kustomization.yaml"
rc=0; run_deploy "${case_dir}" "P P P" || rc=$?
expect "instance-count change uses the topology deadline" '[[ ${rc} -eq 0 ]] && grep -q "transition=topology, converge deadline=7s" "${case_dir}/out.log"'

new_deploy_case forbidden single ha-sync yes
rc=0; run_deploy "${case_dir}" "P P P" || rc=$?
expect "forbidden transition fails before apply" '[[ ${rc} -ne 0 ]] && ! grep -q " apply " "${case_dir}/calls.log"'
expect "preflight failure RESULT" '[[ "$(last_line "${case_dir}")" == "RESULT: preflight=FAIL, apply=NOT_RUN, converge=NOT_RUN, semantic=NOT_RUN, replication_mode=NOT_RUN" ]]'

# ------------------------------------------------------ job timeout budget
# Test deadlines: configuration transition = 240 + 3 + 12 + 180 + 360 = 795s,
# topology transition = 240 + 7 + 12 + 180 + 360 = 799s.
iso_ago() { python3 -c 'import sys,datetime; print((datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(seconds=int(sys.argv[1]))).strftime("%Y-%m-%dT%H:%M:%SZ"))' "$1"; }
no_apply() { ! grep -q " apply " "$1/calls.log"; }
budget_failed() { no_apply "$1" && [[ "$(last_line "$1")" == "RESULT: preflight=FAIL(job-timeout-budget), apply=NOT_RUN, converge=NOT_RUN, semantic=NOT_RUN, replication_mode=NOT_RUN" ]]; }

new_deploy_case budget-short ha-async ha-sync yes
rc=0; LOCAL_TIMEOUT=600 run_deploy "${case_dir}" "P P P" || rc=$?
expect "budget above the timeout fails before any apply" '[[ ${rc} -ne 0 ]] && budget_failed "${case_dir}"'
expect "budget message names required, remaining and where to adjust" 'grep -q "required 795s" "${case_dir}/out.log" && grep -q "remaining 6[0-9][0-9]s\|remaining 5[0-9][0-9]s" "${case_dir}/out.log" && grep -q "runner Maximum job timeout" "${case_dir}/out.log"'

new_deploy_case budget-exact ha-async ha-sync yes
rc=0; LOCAL_TIMEOUT=900 run_deploy "${case_dir}" "P P P" || rc=$?
expect "budget that fits proceeds to apply" '[[ ${rc} -eq 0 ]] && grep -q " apply -k " "${case_dir}/calls.log"'

new_deploy_case budget-ci-ok ha-async ha-sync yes
rc=0; LOCAL_TIMEOUT="" run_deploy "${case_dir}" "P P P" CI=true CI_JOB_TIMEOUT=1800 CI_JOB_STARTED_AT="$(iso_ago 30)" || rc=$?
expect "CI with enough remaining time proceeds" '[[ ${rc} -eq 0 ]] && grep -q "Job timeout budget: required 795s" "${case_dir}/out.log"'

new_deploy_case budget-ci-elapsed ha-async ha-sync yes
rc=0; LOCAL_TIMEOUT="" run_deploy "${case_dir}" "P P P" CI=true CI_JOB_TIMEOUT=1800 CI_JOB_STARTED_AT="$(iso_ago 1500)" || rc=$?
expect "elapsed job time is subtracted" '[[ ${rc} -ne 0 ]] && budget_failed "${case_dir}"'

new_deploy_case budget-ci-missing ha-async ha-sync yes
rc=0; LOCAL_TIMEOUT="" run_deploy "${case_dir}" "P P P" CI=true CI_JOB_STARTED_AT="$(iso_ago 30)" || rc=$?
expect "CI without CI_JOB_TIMEOUT fails closed" '[[ ${rc} -ne 0 ]] && budget_failed "${case_dir}"'

new_deploy_case budget-ci-nonnumeric ha-async ha-sync yes
rc=0; LOCAL_TIMEOUT="" run_deploy "${case_dir}" "P P P" CI=true CI_JOB_TIMEOUT=30m CI_JOB_STARTED_AT="$(iso_ago 30)" || rc=$?
expect "CI with non-numeric CI_JOB_TIMEOUT fails closed" '[[ ${rc} -ne 0 ]] && budget_failed "${case_dir}"'

new_deploy_case budget-ci-no-start ha-async ha-sync yes
rc=0; LOCAL_TIMEOUT="" run_deploy "${case_dir}" "P P P" CI=true CI_JOB_TIMEOUT=3600 || rc=$?
expect "CI without CI_JOB_STARTED_AT fails closed" '[[ ${rc} -ne 0 ]] && budget_failed "${case_dir}"'

new_deploy_case budget-ci-bad-start ha-async ha-sync yes
rc=0; LOCAL_TIMEOUT="" run_deploy "${case_dir}" "P P P" CI=true CI_JOB_TIMEOUT=3600 CI_JOB_STARTED_AT="yesterday" || rc=$?
expect "CI with malformed CI_JOB_STARTED_AT fails closed" '[[ ${rc} -ne 0 ]] && budget_failed "${case_dir}"'

new_deploy_case budget-ci-bypass ha-async ha-sync yes
rc=0; LOCAL_TIMEOUT=3600 run_deploy "${case_dir}" "P P P" CI=true CI_JOB_TIMEOUT=3600 CI_JOB_STARTED_AT="$(iso_ago 30)" || rc=$?
expect "local timeout variable is refused in CI" '[[ ${rc} -ne 0 ]] && budget_failed "${case_dir}"'

new_deploy_case budget-local-missing ha-async ha-sync yes
rc=0; LOCAL_TIMEOUT="" run_deploy "${case_dir}" "P P P" || rc=$?
expect "outside CI a timeout must be given explicitly" '[[ ${rc} -ne 0 ]] && budget_failed "${case_dir}"'

new_deploy_case budget-topology single ha-async yes
sed -i 's|overlays/ha-sync|overlays/ha-async|' "${case_dir}/tree/k3s/database/cloudnative-pg/environments/dev/kustomization.yaml"
rc=0; LOCAL_TIMEOUT=797 run_deploy "${case_dir}" "P P P" || rc=$?
expect "topology transition budgets its own longer deadline" '[[ ${rc} -ne 0 ]] && budget_failed "${case_dir}" && grep -q "required 799s" "${case_dir}/out.log"'

# ------------------------------------------- emergency sync demotion path
to_async() { sed -i 's|overlays/ha-sync|overlays/ha-async|' "$1/tree/k3s/database/cloudnative-pg/environments/dev/kustomization.yaml"; }
preflight_refused() { no_apply "$1" && last_line "$1" | grep -q "^RESULT: preflight=FAIL, apply=NOT_RUN"; }

new_deploy_case demotion-node-down ha-sync ha-async node-down node-down
to_async "${case_dir}"
rc=0; run_deploy "${case_dir}" "D" || rc=$?
expect "demotion with a DB node down passes preflight and applies" 'grep -q "EMERGENCY SYNC DEMOTION (ha-sync -> ha-async)" "${case_dir}/out.log" && grep -q " apply -k " "${case_dir}/calls.log"'
expect "demotion with a node down still fails the job" '[[ ${rc} -ne 0 ]]'
expect "demotion RESULT separates topology failure from sync release" '[[ "$(last_line "${case_dir}")" == "RESULT: preflight=OK, apply=OK, converge=FAIL, semantic=FAIL(cluster.ready_condition,cluster.ready_instances,pods.topology,pg.replication_set), replication_mode=PASS(async)" ]]'

new_deploy_case demotion-healthy ha-sync ha-async yes
to_async "${case_dir}"
rc=0; run_deploy "${case_dir}" "P P P" || rc=$?
expect "demotion with all nodes healthy succeeds normally" '[[ ${rc} -eq 0 ]] && grep -q "EMERGENCY SYNC DEMOTION" "${case_dir}/out.log"'

new_deploy_case promote-node-down ha-async ha-sync node-down
rc=0; run_deploy "${case_dir}" "P P P" || rc=$?
expect "ha-async -> ha-sync with a node down is refused before apply" '[[ ${rc} -ne 0 ]] && preflight_refused "${case_dir}" && grep -q "HA node readiness" "${case_dir}/out.log"'

new_deploy_case scale-up-node-down single ha-async node-down
to_async "${case_dir}"
rc=0; run_deploy "${case_dir}" "P P P" || rc=$?
expect "single -> ha-async with a node down is refused before apply" '[[ ${rc} -ne 0 ]] && preflight_refused "${case_dir}" && ! grep -q "EMERGENCY" "${case_dir}/out.log"'

new_deploy_case reapply-async-node-down ha-async ha-async node-down
to_async "${case_dir}"
rc=0; run_deploy "${case_dir}" "P P P" || rc=$?
expect "live ha-async (not ha-sync) gets no exemption" '[[ ${rc} -ne 0 ]] && preflight_refused "${case_dir}" && ! grep -q "EMERGENCY" "${case_dir}/out.log"'

new_deploy_case demotion-primary-down ha-sync ha-async primary-down
to_async "${case_dir}"
rc=0; run_deploy "${case_dir}" "P P P" || rc=$?
expect "demotion is refused when the primary is not Ready" '[[ ${rc} -ne 0 ]] && preflight_refused "${case_dir}" && grep -q "primary is not Running/Ready" "${case_dir}/out.log"'

# Real verifier after the demotion with app-03 down.
case_dir="${WORK}/verify-node-down"; write_fixtures "${case_dir}" ha-async ha-async node-down node-down
cp "${case_dir}/cluster-after.json" "${case_dir}/cluster.json"; make_tree "${case_dir}/tree"; to_async "${case_dir}"
rc=0; run_verify "${case_dir}" --expect-from=git || rc=$?
expect "node down + sync released: overall FAIL" '[[ ${rc} -ne 0 ]] && grep -q "^SUMMARY: FAIL(cluster.ready_condition,cluster.ready_instances,pods.topology,pg.replication_set)$" "${case_dir}/out.log"'
expect "node down + sync released: replication mode PASS" 'grep -q "^REPLICATION-MODE: PASS(async)$" "${case_dir}/out.log"'
expect "replication mode is in the JSON report" 'python3 -c "import json,sys; r=json.load(open(sys.argv[1])); assert r[\"replication_mode\"][\"result\"]==\"PASS\" and r[\"result\"]==\"FAIL\"" "${case_dir}/tree/cnpg-verify-report/verify-report.json"'

case_dir="${WORK}/verify-node-down-sync-kept"; write_fixtures "${case_dir}" ha-async ha-async node-down-sync-kept node-down
cp "${case_dir}/cluster-after.json" "${case_dir}/cluster.json"; make_tree "${case_dir}/tree"; to_async "${case_dir}"
rc=0; run_verify "${case_dir}" --expect-from=git || rc=$?
expect "node down + sync not released: replication mode FAIL" '[[ ${rc} -ne 0 ]] && grep -q "^REPLICATION-MODE: FAIL(async: not applied at runtime: pg.synchronous_standby_names,pg.sync_state)$" "${case_dir}/out.log"'

# ------------------------------------------------------------ hibernation
hibernate_fixture() {
  python3 - "$1" <<'PY'
import json, sys
path = sys.argv[1]
cluster = json.load(open(path))
cluster.setdefault("metadata", {}).setdefault("annotations", {})["cnpg.io/hibernation"] = "on"
json.dump(cluster, open(path, "w"))
PY
}
new_deploy_case hibernated ha-sync ha-sync yes
hibernate_fixture "${case_dir}/cluster.json"
rc=0; run_deploy "${case_dir}" "P P P" || rc=$?
expect "hibernated cluster: deploy fails before any apply" '[[ ${rc} -ne 0 ]] && ! grep -q " apply " "${case_dir}/calls.log" && grep -q "OPS_TASK=cnpg-resume" "${case_dir}/out.log"'
expect "hibernated cluster: RESULT is a preflight failure" '[[ "$(last_line "${case_dir}")" == "RESULT: preflight=FAIL, apply=NOT_RUN, converge=NOT_RUN, semantic=NOT_RUN, replication_mode=NOT_RUN" ]]'

case_dir="${WORK}/verify-hibernated"; write_fixtures "${case_dir}" ha-sync ha-sync ok yes
cp "${case_dir}/cluster-after.json" "${case_dir}/cluster.json"; make_tree "${case_dir}/tree"
hibernate_fixture "${case_dir}/cluster.json"
rc=0; run_verify "${case_dir}" --expect-from=live || rc=$?
expect "verifier fails a hibernated cluster with the resume hint" '[[ ${rc} -ne 0 ]] && grep -q "cluster.not_hibernated" "${case_dir}/out.log" && grep -q "OPS_TASK=cnpg-resume" "${case_dir}/out.log"'

if [[ "${failures}" -ne 0 ]]; then
  echo "${failures} CNPG deploy/verify behaviour test(s) failed." >&2
  exit 1
fi
echo "CNPG deploy/verify behaviour tests passed."
