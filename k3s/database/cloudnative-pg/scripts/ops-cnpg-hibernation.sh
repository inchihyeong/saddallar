#!/usr/bin/env bash
# OPS_TASK=cnpg-hibernate / cnpg-resume: declarative CNPG hibernation.
#
#   ops-cnpg-hibernation.sh on   healthy cluster (live verifier PASS) ->
#                                annotation cnpg.io/hibernation=on, wait until
#                                every instance Pod is gone (PVCs are kept)
#   ops-cnpg-hibernation.sh off  hibernated cluster, DB nodes available for the
#                                live profile -> remove the annotation, wait for
#                                CNPG_REQUIRED_CONSECUTIVE_PASSES live passes
# The annotation lives outside Git on purpose; cnpg-deploy, database-migrate
# and the schema checks fail closed while it is set. Nothing is reverted
# automatically when the wait fails.
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/ops-common.sh"

ACTION="${1:-}"
HIBERNATE_SECONDS="${CNPG_HIBERNATE_SECONDS:-600}"
RESUME_SECONDS="${CNPG_RESUME_SECONDS:-1200}"
RESULT_PREFLIGHT="NOT_RUN" RESULT_ANNOTATE="NOT_RUN" RESULT_WAIT="NOT_RUN"
trap 'status=$?; rm -rf -- "${TMP_DIR}"; echo "RESULT: action=${ACTION:-none}, preflight=${RESULT_PREFLIGHT}, annotate=${RESULT_ANNOTATE}, wait=${RESULT_WAIT}"; exit "${status}"' EXIT

[[ "${ACTION}" == "on" || "${ACTION}" == "off" ]] || fail "Usage: ops-cnpg-hibernation.sh on|off"
for budget in "${HIBERNATE_SECONDS}" "${RESUME_SECONDS}"; do
  [[ "${budget}" =~ ^[1-9][0-9]*$ ]] || fail "CNPG_HIBERNATE_SECONDS/CNPG_RESUME_SECONDS must be positive integers."
done

section_start hibernation_preflight "Hibernation ${ACTION} preflight"
RESULT_PREFLIGHT="FAIL"
ops_can_i get clusters.postgresql.cnpg.io
ops_can_i patch clusters.postgresql.cnpg.io
ops_can_i list pods
ops_can_i list persistentvolumeclaims
ops_get_cluster "${TMP_DIR}/cluster.json"
hibernated="$(ops_hibernated "${TMP_DIR}/cluster.json")"
if [[ "${ACTION}" == "on" ]]; then
  [[ "${hibernated}" == "false" ]] || fail "Cluster ${CLUSTER} is already hibernated. Nothing was changed."
  bash "${VERIFY_SCRIPT}" --expect-from=live --report-dir="${REPORT_DIR}" --label=hibernate-preflight || \
    fail "Live verifier must PASS before hibernation. Nothing was changed."
else
  [[ "${hibernated}" == "true" ]] || fail "Cluster ${CLUSTER} is not hibernated. Nothing was changed."
  python3 "${SCRIPTS_DIR}/cnpg_profiles.py" live "${TMP_DIR}/cluster.json" > "${TMP_DIR}/profile.txt" || \
    fail "Could not classify the live Cluster profile."
  profile="$(head -n 1 "${TMP_DIR}/profile.txt")"
  [[ "$(kube auth can-i get nodes)" == "yes" ]] || fail "Agent RBAC lacks get permission for nodes."
  if [[ "${profile}" == "single" ]]; then
    kube get nodes -l database-single=primary -o json > "${TMP_DIR}/nodes.json" || fail "Could not list database-single nodes."
    python3 "${SCRIPTS_DIR}/cnpg_preflight.py" single-node "${TMP_DIR}/nodes.json" >/dev/null || \
      fail "The database-single=primary node is not Ready; start it before resuming. Nothing was changed."
  else
    kube get nodes -l database=postgres -o json > "${TMP_DIR}/nodes.json" || fail "Could not list database nodes."
    python3 "${SCRIPTS_DIR}/cnpg_preflight.py" ha-nodes "${TMP_DIR}/nodes.json" || \
      fail "Not enough Ready database=postgres nodes for ${profile}; start them before resuming. Nothing was changed."
  fi
  echo "Resume preflight passed (live profile ${profile})."
fi
RESULT_PREFLIGHT="OK"
section_end hibernation_preflight

section_start hibernation_annotate "Set hibernation ${ACTION}"
RESULT_ANNOTATE="FAIL"
if [[ "${ACTION}" == "on" ]]; then
  kube -n "${NAMESPACE}" annotate cluster "${CLUSTER}" --overwrite cnpg.io/hibernation=on
else
  kube -n "${NAMESPACE}" annotate cluster "${CLUSTER}" cnpg.io/hibernation-
fi
RESULT_ANNOTATE="OK"
section_end hibernation_annotate

section_start hibernation_wait "Wait for hibernation ${ACTION}"
RESULT_WAIT="FAIL"
waited="false"
if [[ "${ACTION}" == "on" ]]; then
  deadline=$((SECONDS + HIBERNATE_SECONDS))
  while (( SECONDS < deadline )); do
    ops_get_cluster "${TMP_DIR}/cluster.json"
    kube -n "${NAMESPACE}" get pods -l "${INSTANCE_SELECTOR}" -o json > "${TMP_DIR}/pods.json"
    kube -n "${NAMESPACE}" get pvc -l "cnpg.io/cluster=${CLUSTER}" -o json > "${TMP_DIR}/pvcs.json"
    if state="$(python3 - "${TMP_DIR}/cluster.json" "${TMP_DIR}/pods.json" "${TMP_DIR}/pvcs.json" <<'PY'
import json
import sys

cluster, pods, pvcs = (json.load(open(path)) for path in sys.argv[1:4])
condition = next((c for c in (cluster.get("status") or {}).get("conditions", []) or []
                  if c.get("type") == "cnpg.io/hibernation"), {})
pod_count, pvc_count = len(pods.get("items", [])), len(pvcs.get("items", []))
print(f"condition={condition.get('status', 'absent')} pods={pod_count} pvcs={pvc_count}")
raise SystemExit(0 if condition.get("status") == "True" and pod_count == 0 and pvc_count > 0 else 1)
PY
)"; then
      echo "${state}"
      waited="true"
      break
    fi
    echo "waiting: ${state}"
    sleep "${POLL_INTERVAL_SECONDS}"
  done
  summary="FAIL(hibernation not complete within ${HIBERNATE_SECONDS}s)"
else
  if cnpg_wait_for_runtime live "${RESUME_SECONDS}" "${POLL_INTERVAL_SECONDS}" resume; then
    waited="true"
  fi
  summary="${CNPG_WAIT_SUMMARY:-FAIL}"
fi
section_end hibernation_wait
if [[ "${waited}" != "true" ]]; then
  RESULT_WAIT="${summary}"
  bash "${VERIFY_SCRIPT}" --diagnostics-only --report-dir="${REPORT_DIR}" || true
  fail "Hibernation ${ACTION} did not complete. No automatic revert; follow the CNPG runbook."
fi
RESULT_WAIT="OK"
echo "Hibernation ${ACTION} complete."
