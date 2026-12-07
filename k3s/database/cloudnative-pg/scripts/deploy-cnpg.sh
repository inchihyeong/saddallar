#!/usr/bin/env bash
# CNPG Dev deploy: preflight -> server dry-run -> apply -> (A) Cluster converge
# -> (B) runtime semantic verification polling -> (C) stability (3 consecutive
# passes). Success means PostgreSQL runtime matches the Git target profile, not
# just that apply succeeded. No corrective mutation (reload, switchover,
# rollback) is ever attempted; failures stop with diagnostics.
set -euo pipefail
umask 077

ROOT_DIR="${CI_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)}"
CNPG_DIR="${ROOT_DIR}/k3s/database/cloudnative-pg"
ENV_DIR="${CNPG_DIR}/environments/dev"
VERIFY_SCRIPT="${CNPG_DIR}/scripts/verify-cnpg-runtime.sh"
REPORT_DIR="${ROOT_DIR}/cnpg-verify-report"
EXPECTED_CONTEXT="s15-fintech-finance-sub1/S15P21D103:runtime-dev"
KUBE_CONTEXT="${KUBE_CONTEXT:-}"
KUBE_NAMESPACE="${KUBE_NAMESPACE:-saddallar}"
# (A) deadline for transitions that change the instance count (single <-> ha-async).
CONVERGE_TOPOLOGY_SECONDS="${CNPG_CONVERGE_TOPOLOGY_SECONDS:-1200}"
# (A) deadline for configuration-only transitions (ha-async <-> ha-sync, re-apply).
CONVERGE_CONFIG_SECONDS="${CNPG_CONVERGE_CONFIG_SECONDS:-300}"
# (B)+(C) deadline for the semantic verification polling.
SEMANTIC_SECONDS="${CNPG_SEMANTIC_SECONDS:-300}"
POLL_INTERVAL_SECONDS="${CNPG_POLL_INTERVAL_SECONDS:-10}"
# Job timeout budget (checked against the effective GitLab job timeout before
# apply): remaining preflight + dry-run + apply, one verify round that starts
# just before the semantic deadline (collector timeout 150s + margin), and the
# failure path (one judged report round + diagnostics bundle).
PREP_MARGIN_SECONDS=240
ROUND_OVERRUN_SECONDS=180
DIAGNOSTICS_MARGIN_SECONDS=360
TMP_DIR="$(mktemp -d)"

RESULT_PREFLIGHT="NOT_RUN"
RESULT_APPLY="NOT_RUN"
RESULT_CONVERGE="NOT_RUN"
RESULT_SEMANTIC="NOT_RUN"
# Whether the runtime replication mode (sync/async) matches the target, from
# the verifier's REPLICATION-MODE line. Report only; it never decides success.
RESULT_REPLICATION_MODE="NOT_RUN"
print_result() {
  local status=$?
  rm -rf -- "${TMP_DIR}"
  echo "RESULT: preflight=${RESULT_PREFLIGHT}, apply=${RESULT_APPLY}, converge=${RESULT_CONVERGE}, semantic=${RESULT_SEMANTIC}, replication_mode=${RESULT_REPLICATION_MODE}"
  exit "${status}"
}
trap print_result EXIT
trap 'exit 130' INT TERM

fail() {
  echo "$1" >&2
  exit 1
}

# shellcheck source=cnpg-runtime-wait.sh
source "${CNPG_DIR}/scripts/cnpg-runtime-wait.sh"

section_start() {
  printf '\e[0Ksection_start:%s:%s[collapsed=%s]\r\e[0K%s\n' "$(date +%s)" "$1" "${3:-false}" "$2"
}
section_end() {
  printf '\e[0Ksection_end:%s:%s\r\e[0K\n' "$(date +%s)" "$1"
}

section_start cnpg_preflight "CNPG preflight"
RESULT_PREFLIGHT="FAIL"
for command_name in kubectl python3; do
  command -v "${command_name}" >/dev/null || fail "${command_name} is required."
done
[[ "${KUBE_CONTEXT}" == "${EXPECTED_CONTEXT}" ]] || fail "Refusing deployment outside runtime-dev Agent context."
[[ "${KUBE_NAMESPACE}" == "saddallar" ]] || fail "Refusing deployment outside namespace saddallar."
for value_name in CONVERGE_TOPOLOGY_SECONDS CONVERGE_CONFIG_SECONDS SEMANTIC_SECONDS POLL_INTERVAL_SECONDS; do
  [[ "${!value_name}" =~ ^[1-9][0-9]*$ ]] || fail "${value_name} must be a positive integer."
done
[[ "$(kubectl config current-context)" == "${KUBE_CONTEXT}" ]] || fail "kubectl current context does not match runtime-dev."

can_i() {
  local verb="$1" resource="$2" namespace="${3-${KUBE_NAMESPACE}}" result
  if [[ -n "${namespace}" ]]; then
    result="$(kubectl --context "${KUBE_CONTEXT}" auth can-i "${verb}" "${resource}" -n "${namespace}")"
  else
    result="$(kubectl --context "${KUBE_CONTEXT}" auth can-i "${verb}" "${resource}")"
  fi
  [[ "${result}" == "yes" ]] || fail "Agent RBAC lacks ${verb} permission for ${resource}."
}

can_i get clusters.postgresql.cnpg.io
can_i patch clusters.postgresql.cnpg.io
can_i get pods
can_i list pods
can_i get persistentvolumeclaims
can_i list persistentvolumeclaims
can_i get nodes ""
can_i list nodes ""
# Runtime verification runs after apply; refuse to apply if it cannot run.
can_i get failoverquorums.postgresql.cnpg.io
can_i create jobs.batch
can_i get jobs.batch
can_i delete jobs.batch
can_i list events
[[ "$(kubectl --context "${KUBE_CONTEXT}" auth can-i get pods --subresource=log -n "${KUBE_NAMESPACE}")" == "yes" ]] || \
  fail "Agent RBAC lacks get permission for pods/log."
kubectl --context "${KUBE_CONTEXT}" -n "${KUBE_NAMESPACE}" get secret saddallar-db-monitor -o name >/dev/null || \
  fail "Secret saddallar-db-monitor is missing; create it as documented in the CNPG README before deploying."

kubectl --context "${KUBE_CONTEXT}" -n "${KUBE_NAMESPACE}" \
  get cluster saddallar-db -o json > "${TMP_DIR}/current.json" || \
  fail "Existing Cluster saddallar-db was not found; this deploy path only updates it."
[[ "$(python3 "${CNPG_DIR}/scripts/cnpg_profiles.py" hibernated "${TMP_DIR}/current.json")" == "false" ]] || \
  fail "Cluster saddallar-db is hibernated (cnpg.io/hibernation); run the ops pipeline OPS_TASK=cnpg-resume first. Nothing was applied."
kubectl kustomize "${ENV_DIR}" > "${TMP_DIR}/desired.yaml"

DESIRED_DATA="$(python3 "${CNPG_DIR}/scripts/cnpg_profiles.py" rendered "${TMP_DIR}/desired.yaml")" || \
  fail "Could not inspect rendered Dev profile."
mapfile -t DESIRED <<< "${DESIRED_DATA}"
[[ "${#DESIRED[@]}" -eq 3 ]] || fail "Could not determine active Dev profile."
DESIRED_PROFILE="${DESIRED[0]}" DESIRED_INSTANCES="${DESIRED[1]}" DESIRED_SYNC="${DESIRED[2]}"

if [[ "${DESIRED_INSTANCES}" == "3" ]]; then
  # ha-sync -> ha-async only removes synchronous replication: same instance
  # count, no new Pod to schedule. It is the emergency path when a DB node is
  # lost under dataDurability=required, so it must not depend on 3 Ready DB
  # nodes. The rule lives in cnpg_profiles.is_sync_demotion only.
  SYNC_DEMOTION="$(python3 "${CNPG_DIR}/scripts/cnpg_profiles.py" demotion \
    "${TMP_DIR}/current.json" "${TMP_DIR}/desired.yaml")" || \
    fail "Could not evaluate the ha-sync -> ha-async demotion rule."
  if [[ "${SYNC_DEMOTION}" == "true" ]]; then
    PRIMARY_JSON="$(kubectl --context "${KUBE_CONTEXT}" -n "${KUBE_NAMESPACE}" \
      get pods -l 'cnpg.io/cluster=saddallar-db,cnpg.io/podRole=instance,cnpg.io/instanceRole=primary' -o json)" || \
      fail "Could not inspect the current primary for the sync demotion."
    printf '%s\n' "${PRIMARY_JSON}" > "${TMP_DIR}/primary-pods.json"
    DEMOTION_PRIMARY="$(python3 "${CNPG_DIR}/scripts/cnpg_preflight.py" primary-ready "${TMP_DIR}/primary-pods.json")" || \
      fail "Emergency sync demotion refused: the current primary is not Running/Ready."
    echo "EMERGENCY SYNC DEMOTION (ha-sync -> ha-async): DB node count/hostname preflight exempted; primary $(head -n 1 <<< "${DEMOTION_PRIMARY}") is Running/Ready. Post-deploy gates are unchanged."
  else
    DB_NODES="$(kubectl --context "${KUBE_CONTEXT}" get nodes -l database=postgres -o json)" || \
      fail "Could not inspect database=postgres nodes before HA deployment."
    printf '%s\n' "${DB_NODES}" > "${TMP_DIR}/db-nodes.json"
    python3 "${CNPG_DIR}/scripts/cnpg_preflight.py" ha-nodes "${TMP_DIR}/db-nodes.json" || \
      fail "HA node readiness/schedulability preflight failed."
  fi
fi

CURRENT_DATA="$(python3 - "${TMP_DIR}/current.json" <<'PY'
import json
import sys

with open(sys.argv[1]) as stream:
    spec = json.load(stream).get("spec", {})
instances = spec.get("instances")
if not isinstance(instances, int):
    raise SystemExit("Live Cluster has invalid spec.instances")
print(instances)
print("true" if spec.get("postgresql", {}).get("synchronous") else "false")
PY
)" || fail "Could not inspect live Cluster profile."
mapfile -t CURRENT <<< "${CURRENT_DATA}"
[[ "${#CURRENT[@]}" -eq 2 ]] || fail "Could not determine live Cluster state."

if [[ "${CURRENT[0]}" == "1" && "${DESIRED_SYNC}" == "true" ]]; then
  fail "Unsafe direct transition single -> ha-sync. Apply ha-async and verify catch-up first."
fi
if [[ "${CURRENT[1]}" == "true" && "${DESIRED_INSTANCES}" == "1" ]]; then
  fail "Unsafe direct transition ha-sync -> single. Apply ha-async and verify sync removal first."
fi

if [[ "${DESIRED_PROFILE}" == "single" ]]; then
  SINGLE_NODES="$(kubectl --context "${KUBE_CONTEXT}" get nodes -l database-single=primary -o json)" || \
    fail "Could not inspect the designated single DB node."
  printf '%s\n' "${SINGLE_NODES}" > "${TMP_DIR}/single-nodes.json"
  SINGLE_NODE="$(python3 "${CNPG_DIR}/scripts/cnpg_preflight.py" single-node "${TMP_DIR}/single-nodes.json")" || \
    fail "Designated single-node preflight failed."

  PRIMARY_JSON="$(kubectl --context "${KUBE_CONTEXT}" -n "${KUBE_NAMESPACE}" \
    get pods -l 'cnpg.io/cluster=saddallar-db,cnpg.io/podRole=instance,cnpg.io/instanceRole=primary' -o json)" || \
    fail "Could not inspect current primary before single-node placement."
  printf '%s\n' "${PRIMARY_JSON}" > "${TMP_DIR}/primary-pods.json"
  PRIMARY_DATA="$(python3 "${CNPG_DIR}/scripts/cnpg_preflight.py" single-primary \
    "${TMP_DIR}/primary-pods.json" "${SINGLE_NODE}")" || \
    fail "Primary placement preflight failed; controlled switchover may be required."
  mapfile -t PRIMARY <<< "${PRIMARY_DATA}"
  [[ "${#PRIMARY[@]}" -eq 2 ]] || fail "Could not determine current primary placement."
  echo "Verified single placement: designated node=${SINGLE_NODE}, current primary pod=${PRIMARY[0]}, node=${PRIMARY[1]}"
fi

if [[ "${CURRENT[0]}" != "${DESIRED_INSTANCES}" ]]; then
  TRANSITION="topology"
  CONVERGE_SECONDS="${CONVERGE_TOPOLOGY_SECONDS}"
else
  TRANSITION="configuration"
  CONVERGE_SECONDS="${CONVERGE_CONFIG_SECONDS}"
fi
# The effective job timeout is CI_JOB_TIMEOUT (GitLab applies the smaller of
# the project/job timeout and the runner maximum), not the timeout: keyword.
# A job killed by the timeout leaves no diagnostics, so refuse to apply unless
# the whole worst-case path fits in the time that is left.
fail_budget() {
  RESULT_PREFLIGHT="FAIL(job-timeout-budget)"
  fail "$1"
}
if [[ "${CI:-}" == "true" ]]; then
  [[ -z "${CNPG_LOCAL_JOB_TIMEOUT_SECONDS:-}" ]] || \
    fail_budget "CNPG_LOCAL_JOB_TIMEOUT_SECONDS is for local runs only and must not be set in CI."
  [[ "${CI_JOB_TIMEOUT:-}" =~ ^[1-9][0-9]*$ ]] || \
    fail_budget "CI_JOB_TIMEOUT is missing or not a positive integer; cannot verify the job timeout budget."
  JOB_TIMEOUT_SECONDS="${CI_JOB_TIMEOUT}"
  ELAPSED_SECONDS="$(python3 - "${CI_JOB_STARTED_AT:-}" <<'PY'
import sys
from datetime import datetime, timezone

try:
    started = datetime.fromisoformat(sys.argv[1].replace("Z", "+00:00"))
except ValueError:
    raise SystemExit(1)
if started.tzinfo is None:
    raise SystemExit(1)
elapsed = (datetime.now(timezone.utc) - started).total_seconds()
if elapsed < -60:
    raise SystemExit(1)
print(max(0, int(elapsed)))
PY
)" || fail_budget "CI_JOB_STARTED_AT is missing or not an ISO 8601 timestamp; cannot verify the job timeout budget."
else
  [[ "${CNPG_LOCAL_JOB_TIMEOUT_SECONDS:-}" =~ ^[1-9][0-9]*$ ]] || \
    fail_budget "Outside CI, set CNPG_LOCAL_JOB_TIMEOUT_SECONDS to the timeout this run must fit in."
  JOB_TIMEOUT_SECONDS="${CNPG_LOCAL_JOB_TIMEOUT_SECONDS}"
  ELAPSED_SECONDS="${SECONDS}"
fi
REQUIRED_SECONDS=$((PREP_MARGIN_SECONDS + CONVERGE_SECONDS + SEMANTIC_SECONDS + ROUND_OVERRUN_SECONDS + DIAGNOSTICS_MARGIN_SECONDS))
REMAINING_SECONDS=$((JOB_TIMEOUT_SECONDS - ELAPSED_SECONDS))
if (( REQUIRED_SECONDS > REMAINING_SECONDS )); then
  fail_budget "Job timeout budget too small for a ${TRANSITION} transition: required ${REQUIRED_SECONDS}s (prep ${PREP_MARGIN_SECONDS} + converge ${CONVERGE_SECONDS} + semantic ${SEMANTIC_SECONDS} + round overrun ${ROUND_OVERRUN_SECONDS} + diagnostics ${DIAGNOSTICS_MARGIN_SECONDS}), remaining ${REMAINING_SECONDS}s (job timeout ${JOB_TIMEOUT_SECONDS}s - elapsed ${ELAPSED_SECONDS}s). Raise the project Timeout (Settings > CI/CD > General pipelines) and the runner Maximum job timeout, or lower the CNPG_* deadlines. Nothing was applied."
fi
echo "Job timeout budget: required ${REQUIRED_SECONDS}s <= remaining ${REMAINING_SECONDS}s (timeout ${JOB_TIMEOUT_SECONDS}s, elapsed ${ELAPSED_SECONDS}s)"
echo "CNPG preflight passed: profile=${DESIRED_PROFILE}, instances=${DESIRED_INSTANCES}, transition=${TRANSITION}, converge deadline=${CONVERGE_SECONDS}s"
RESULT_PREFLIGHT="OK"
section_end cnpg_preflight

section_start cnpg_dry_run "Server-side dry-run"
kubectl --context "${KUBE_CONTEXT}" -n "${KUBE_NAMESPACE}" apply --dry-run=server -k "${ENV_DIR}"
section_end cnpg_dry_run

section_start cnpg_apply "Apply environments/dev"
RESULT_APPLY="FAIL"
kubectl --context "${KUBE_CONTEXT}" -n "${KUBE_NAMESPACE}" apply -k "${ENV_DIR}"
RESULT_APPLY="OK"
section_end cnpg_apply

# (A) The Cluster spec carries the target and the instance Pods are
# Running/Ready with the expected roles on distinct nodes.
section_start cnpg_converge "(A) Cluster convergence"
RESULT_CONVERGE="FAIL"
converged="false"
DEADLINE=$((SECONDS + CONVERGE_SECONDS))
while (( SECONDS < DEADLINE )); do
  ACTUAL_CLUSTER="$(kubectl --context "${KUBE_CONTEXT}" -n "${KUBE_NAMESPACE}" get cluster saddallar-db -o json 2>/dev/null || true)"
  if [[ -n "${ACTUAL_CLUSTER}" ]] \
    && printf '%s' "${ACTUAL_CLUSTER}" > "${TMP_DIR}/actual.json" \
    && [[ "$(python3 "${CNPG_DIR}/scripts/cnpg_profiles.py" live "${TMP_DIR}/actual.json" 2>/dev/null | head -n 1)" == "${DESIRED_PROFILE}" ]] \
    && kubectl --context "${KUBE_CONTEXT}" -n "${KUBE_NAMESPACE}" \
      get pods -l 'cnpg.io/cluster=saddallar-db,cnpg.io/podRole=instance' -o json \
      | python3 -c '
import json, sys
expected = int(sys.argv[1])
pods = [p for p in json.load(sys.stdin).get("items", [])
        if p.get("metadata", {}).get("labels", {}).get("cnpg.io/podRole") == "instance"]
if len(pods) != expected:
    raise SystemExit(1)
nodes, roles = set(), []
for pod in pods:
    status = pod.get("status", {})
    ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in status.get("conditions", []))
    node = pod.get("spec", {}).get("nodeName")
    if status.get("phase") != "Running" or not ready or not node:
        raise SystemExit(1)
    nodes.add(node)
    roles.append(pod.get("metadata", {}).get("labels", {}).get("cnpg.io/instanceRole", ""))
if len(nodes) != expected or roles.count("primary") != 1 or roles.count("replica") != expected - 1:
    raise SystemExit(1)
' "${DESIRED_INSTANCES}"; then
    converged="true"
    break
  fi
  echo "converge: waiting for Cluster spec=${DESIRED_PROFILE} and ${DESIRED_INSTANCES} Running/Ready instance Pod(s)"
  sleep "${POLL_INTERVAL_SECONDS}"
done
section_end cnpg_converge

if [[ "${converged}" != "true" ]]; then
  # One judged round for the report only (the job fails regardless): shows
  # which gates fail and whether the replication mode change reached runtime,
  # e.g. a sync demotion while a DB node is down.
  section_start cnpg_verify "Runtime verification report after convergence failure"
  if bash "${VERIFY_SCRIPT}" --expect-from=git --report-dir="${REPORT_DIR}" \
      --label=after-converge-failure > "${TMP_DIR}/verify.out" 2>&1; then
    RESULT_SEMANTIC="PASS(report-only)"
    bash "${VERIFY_SCRIPT}" --diagnostics-only --report-dir="${REPORT_DIR}" || true
  else
    RESULT_SEMANTIC="$(summary_of "${TMP_DIR}/verify.out")"
  fi
  RESULT_REPLICATION_MODE="$(replication_mode_of "${TMP_DIR}/verify.out")"
  cat "${TMP_DIR}/verify.out"
  section_end cnpg_verify
  fail "CNPG did not converge to ${DESIRED_PROFILE} within ${CONVERGE_SECONDS}s. No corrective action was taken."
fi
RESULT_CONVERGE="OK"

# (B) Poll the read-only runtime verifier against the Git target.
# (C) Succeed only after REQUIRED_CONSECUTIVE_PASSES passes in a row; any
# failure resets the streak. Verifier failure is never downgraded.
section_start cnpg_verify "(B) Runtime semantic verification"
RESULT_SEMANTIC="FAIL"
semantic_passed="false"
if cnpg_wait_for_runtime git "${SEMANTIC_SECONDS}" "${POLL_INTERVAL_SECONDS}" round; then
  semantic_passed="true"
fi
RESULT_REPLICATION_MODE="${CNPG_WAIT_REPLICATION_MODE}"
section_end cnpg_verify

if [[ "${semantic_passed}" != "true" ]]; then
  RESULT_SEMANTIC="${CNPG_WAIT_SUMMARY}"
  bash "${VERIFY_SCRIPT}" --diagnostics-only --report-dir="${REPORT_DIR}" || true
  fail "CNPG runtime did not satisfy ${DESIRED_PROFILE} for ${CNPG_REQUIRED_CONSECUTIVE_PASSES} consecutive checks within ${SEMANTIC_SECONDS}s. No corrective action was taken; see the diagnostics artifact and the CNPG deploy failure runbook."
fi
RESULT_SEMANTIC="OK"
echo "CNPG deploy verified: profile=${DESIRED_PROFILE}, instances=${DESIRED_INSTANCES}, ${CNPG_REQUIRED_CONSECUTIVE_PASSES} consecutive runtime passes"
