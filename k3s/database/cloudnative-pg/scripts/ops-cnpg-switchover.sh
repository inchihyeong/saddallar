#!/usr/bin/env bash
# OPS_TASK=cnpg-switchover: controlled switchover to OPS_TARGET_INSTANCE.
#
#   preflight: live verifier PASS, target is a Running/Ready, unfenced replica
#              (quorum standby under ha-sync), cluster not hibernated
#   switch   : official `kubectl cnpg promote` (pinned plugin; patches only
#              clusters/status targetPrimary)
#   verify   : new primary == target and CNPG_REQUIRED_CONSECUTIVE_PASSES
#              consecutive live verifier passes
# A failure after the promote is reported, never reverted automatically.
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/ops-common.sh"

TARGET="${OPS_TARGET_INSTANCE:-}"
SWITCHOVER_SECONDS="${CNPG_SWITCHOVER_SECONDS:-300}"
RESULT_PREFLIGHT="NOT_RUN" RESULT_PROMOTE="NOT_RUN" RESULT_VERIFY="NOT_RUN"
trap 'status=$?; rm -rf -- "${TMP_DIR}"; echo "RESULT: preflight=${RESULT_PREFLIGHT}, promote=${RESULT_PROMOTE}, verify=${RESULT_VERIFY}"; exit "${status}"' EXIT

section_start switchover_preflight "Switchover preflight"
RESULT_PREFLIGHT="FAIL"
[[ "${TARGET}" =~ ^${CLUSTER}-[0-9]+$ ]] || fail "OPS_TARGET_INSTANCE must name an instance Pod such as ${CLUSTER}-2."
[[ "${SWITCHOVER_SECONDS}" =~ ^[1-9][0-9]*$ ]] || fail "CNPG_SWITCHOVER_SECONDS must be a positive integer."
command -v kubectl-cnpg >/dev/null || fail "kubectl-cnpg plugin is not installed."
ops_can_i get clusters.postgresql.cnpg.io
ops_can_i patch clusters.postgresql.cnpg.io/status
ops_can_i list pods

ops_get_cluster "${TMP_DIR}/cluster.json"
[[ "$(ops_hibernated "${TMP_DIR}/cluster.json")" == "false" ]] || \
  fail "Cluster ${CLUSTER} is hibernated; run OPS_TASK=cnpg-resume first."
bash "${VERIFY_SCRIPT}" --expect-from=live --report-dir="${REPORT_DIR}" --label=switchover-preflight || \
  fail "Live verifier must PASS before a switchover. Nothing was changed."
kube -n "${NAMESPACE}" get pods -l "${INSTANCE_SELECTOR}" -o json > "${TMP_DIR}/pods.json"
python3 - "${TMP_DIR}/cluster.json" "${TMP_DIR}/pods.json" "${REPORT_DIR}/switchover-preflight-report.json" "${TARGET}" <<'PY'
import json
import sys

cluster, pods, report = (json.load(open(path)) for path in sys.argv[1:4])
target = sys.argv[4]
status = cluster.get("status") or {}
annotations = (cluster.get("metadata") or {}).get("annotations") or {}
fenced = json.loads(annotations.get("cnpg.io/fencedInstances", "[]") or "[]")
if target == status.get("currentPrimary"):
    raise SystemExit(f"{target} is already the primary.")
if "*" in fenced or target in fenced:
    raise SystemExit(f"{target} is fenced; it cannot be promoted.")
pod = next((p for p in pods.get("items", []) if p["metadata"]["name"] == target), None)
if pod is None:
    raise SystemExit(f"{target} is not an instance Pod of the cluster.")
labels = pod["metadata"].get("labels", {})
ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in pod.get("status", {}).get("conditions", []))
if labels.get("cnpg.io/instanceRole") != "replica" or pod.get("status", {}).get("phase") != "Running" or not ready:
    raise SystemExit(f"{target} must be a Running, Ready replica.")
if report.get("expected_profile") == "ha-sync":
    rows = {r.get("application_name"): r for r in report.get("replication") or []}
    if (rows.get(target) or {}).get("sync_state") != "quorum":
        raise SystemExit(f"{target} is not a quorum standby (ha-sync); refusing the switchover.")
print(f"Switchover preflight passed: {status.get('currentPrimary')} -> {target} ({report.get('expected_profile')})")
PY
RESULT_PREFLIGHT="OK"
section_end switchover_preflight

section_start switchover_promote "Promote ${TARGET}"
RESULT_PROMOTE="FAIL"
kubectl cnpg promote "${CLUSTER}" "${TARGET}" -n "${NAMESPACE}" --context "${KUBE_CONTEXT}"
RESULT_PROMOTE="OK"
section_end switchover_promote

section_start switchover_verify "Post-switchover verification"
RESULT_VERIFY="FAIL"
verified="false"
if cnpg_wait_for_runtime live "${SWITCHOVER_SECONDS}" "${POLL_INTERVAL_SECONDS}" switchover; then
  ops_get_cluster "${TMP_DIR}/after.json"
  primary="$(python3 -c 'import json,sys; print((json.load(open(sys.argv[1])).get("status") or {}).get("currentPrimary",""))' "${TMP_DIR}/after.json")"
  if [[ "${primary}" == "${TARGET}" ]]; then
    verified="true"
  else
    CNPG_WAIT_SUMMARY="FAIL(primary is ${primary:-unknown}, expected ${TARGET})"
  fi
fi
section_end switchover_verify
if [[ "${verified}" != "true" ]]; then
  RESULT_VERIFY="${CNPG_WAIT_SUMMARY}"
  bash "${VERIFY_SCRIPT}" --diagnostics-only --report-dir="${REPORT_DIR}" || true
  fail "Switchover to ${TARGET} did not verify within ${SWITCHOVER_SECONDS}s. No automatic switch back; follow the CNPG runbook."
fi
RESULT_VERIFY="OK"
echo "Switchover verified: primary is ${TARGET}."
