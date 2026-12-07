#!/usr/bin/env bash
# Read-only CNPG runtime verifier.
#
#   verify-cnpg-runtime.sh --expect-from=git|live [--report-dir=DIR] [--label=NAME]
#                          [--no-diagnostics]
#   verify-cnpg-runtime.sh --diagnostics-only [--report-dir=DIR]
#
# git : expected profile is the rendered environments/dev target
#       (cnpg-deploy post-apply verification only).
# live: expected profile is derived from the live Cluster spec
#       (database-migrate preflight, cnpg-verify).
#
# Kubernetes access goes through kube() and is limited to: auth can-i, get,
# logs, and (in pg-collector.sh) create -f / delete of the collector Job. The
# contract test in test_cnpg_runtime_verify_scripts.py enforces this allowlist.
set +xv
set -euo pipefail
umask 077

ROOT_DIR="${CI_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)}"
CNPG_DIR="${ROOT_DIR}/k3s/database/cloudnative-pg"
SCRIPTS_DIR="${CNPG_DIR}/scripts"
EXPECTED_CONTEXT="s15-fintech-finance-sub1/S15P21D103:runtime-dev"
KUBE_CONTEXT="${KUBE_CONTEXT:-}"
NAMESPACE="saddallar"
CLUSTER="saddallar-db"
INSTANCE_SELECTOR="cnpg.io/cluster=${CLUSTER},cnpg.io/podRole=instance"

EXPECT_FROM=""
MODE="verify"
DIAGNOSE_ON_FAIL="true"
REPORT_DIR="${ROOT_DIR}/cnpg-verify-report"
LABEL="verify"

for arg in "$@"; do
  case "${arg}" in
    --expect-from=git|--expect-from=live) EXPECT_FROM="${arg#--expect-from=}" ;;
    --no-diagnostics) DIAGNOSE_ON_FAIL="false" ;;
    --diagnostics-only) MODE="diagnostics" ;;
    --report-dir=?*) REPORT_DIR="${arg#--report-dir=}" ;;
    --label=?*) LABEL="${arg#--label=}" ;;
    *) echo "Unknown argument: ${arg}" >&2; exit 2 ;;
  esac
done
[[ "${LABEL}" =~ ^[a-z0-9-]+$ ]] || { echo "--label must match [a-z0-9-]+" >&2; exit 2; }
if [[ "${MODE}" == "verify" && -z "${EXPECT_FROM}" ]]; then
  echo "--expect-from=git or --expect-from=live is required." >&2
  exit 2
fi

fail() {
  echo "$1" >&2
  exit 1
}

for command_name in kubectl python3; do
  command -v "${command_name}" >/dev/null || fail "${command_name} is required."
done
[[ "${KUBE_CONTEXT}" == "${EXPECTED_CONTEXT}" ]] || fail "Refusing verification outside runtime-dev Agent context."
[[ "${KUBE_NAMESPACE:-saddallar}" == "${NAMESPACE}" ]] || fail "Refusing verification outside namespace saddallar."
[[ "$(kubectl config current-context)" == "${KUBE_CONTEXT}" ]] || fail "kubectl current context does not match runtime-dev."

kube() {
  kubectl --context "${KUBE_CONTEXT}" "$@"
}

TMP_DIR="$(mktemp -d)"
# shellcheck source=pg-collector.sh
source "${SCRIPTS_DIR}/pg-collector.sh"
cleanup() {
  pg_collector_cleanup
  rm -rf -- "${TMP_DIR}"
}
trap cleanup EXIT INT TERM
mkdir -p "${REPORT_DIR}"

can_i() {
  local verb="$1" resource="$2" scope="${3-${NAMESPACE}}" result
  local -a extra=()
  if [[ "${resource}" == */* ]]; then
    extra=(--subresource="${resource#*/}")
    resource="${resource%%/*}"
  fi
  if [[ -n "${scope}" ]]; then
    result="$(kube auth can-i "${verb}" "${resource}" "${extra[@]}" -n "${scope}")"
  else
    result="$(kube auth can-i "${verb}" "${resource}" "${extra[@]}")"
  fi
  [[ "${result}" == "yes" ]] || fail "Verifier RBAC lacks ${verb} permission for ${resource}${extra[*]:+ ${extra[*]}}."
}

can_i get clusters.postgresql.cnpg.io
can_i get failoverquorums.postgresql.cnpg.io
can_i list pods
can_i get pods/log
can_i list persistentvolumeclaims
can_i list events
can_i list nodes ""
pg_collector_preflight

collect_kubernetes() {
  kube -n "${NAMESPACE}" get cluster "${CLUSTER}" -o json > "${TMP_DIR}/cluster.json"
  kube -n "${NAMESPACE}" get pods -l "${INSTANCE_SELECTOR}" -o json > "${TMP_DIR}/pods.json"
  kube -n "${NAMESPACE}" get pvc -l "cnpg.io/cluster=${CLUSTER}" -o json > "${TMP_DIR}/pvcs.json"
  kube get nodes -l database=postgres -o json > "${TMP_DIR}/nodes.json"
  kube -n "${NAMESPACE}" get failoverquorums.postgresql.cnpg.io "${CLUSTER}" \
    --ignore-not-found -o json > "${TMP_DIR}/failover-quorum.json"
}

# PostgreSQL runtime facts from the primary; a collection failure becomes
# collect_error, which the verdict turns into a hard FAIL.
collect_postgres() {
  pg_collect cnpg-verify postgres "${SCRIPTS_DIR}/sql/cnpg-runtime.sql" "${TMP_DIR}/pg.json"
}

build_snapshot() {
  python3 - "${TMP_DIR}" > "${TMP_DIR}/snapshot.json" <<'PY'
import json
import sys
from pathlib import Path

tmp = Path(sys.argv[1])

def load(name, default):
    text = (tmp / name).read_text(encoding="utf-8").strip() if (tmp / name).exists() else ""
    return json.loads(text) if text else default

print(json.dumps({
    "cluster": load("cluster.json", {}),
    "pods": load("pods.json", {"items": []}),
    "pvcs": load("pvcs.json", {"items": []}),
    "nodes": load("nodes.json", {"items": []}),
    "failover_quorum": load("failover-quorum.json", None),
    "pg": load("pg.json", {"collect_error": "not collected"}),
}))
PY
}

write_diagnostics() {
  local dir="${REPORT_DIR}/diagnostics"
  mkdir -p "${dir}"
  echo "Writing CNPG diagnostics bundle to ${dir} (no Secret data)."
  python3 - "${TMP_DIR}" "${dir}" <<'PY' || true
import json
import sys
from pathlib import Path

tmp, out = Path(sys.argv[1]), Path(sys.argv[2])
snapshot = json.loads((tmp / "snapshot.json").read_text()) if (tmp / "snapshot.json").exists() else {}
cluster = snapshot.get("cluster") or {}
status = cluster.get("status") or {}
(out / "cluster-status.json").write_text(json.dumps({
    "phase": status.get("phase"),
    "phaseReason": status.get("phaseReason"),
    "conditions": status.get("conditions"),
    "instances": status.get("instances"),
    "readyInstances": status.get("readyInstances"),
    "currentPrimary": status.get("currentPrimary"),
    "targetPrimary": status.get("targetPrimary"),
    "instancesStatus": status.get("instancesStatus"),
    "managedRolesStatus": status.get("managedRolesStatus"),
    "spec.instances": (cluster.get("spec") or {}).get("instances"),
    "spec.postgresql.synchronous": ((cluster.get("spec") or {}).get("postgresql") or {}).get("synchronous"),
}, indent=2, default=str) + "\n")
pods = []
for pod in (snapshot.get("pods") or {}).get("items", []):
    meta, pod_status = pod.get("metadata", {}), pod.get("status", {})
    pods.append({
        "name": meta.get("name"),
        "role": (meta.get("labels") or {}).get("cnpg.io/instanceRole"),
        "node": pod.get("spec", {}).get("nodeName"),
        "phase": pod_status.get("phase"),
        "ready": any(c.get("type") == "Ready" and c.get("status") == "True"
                     for c in pod_status.get("conditions", []) or []),
    })
(out / "pods.json").write_text(json.dumps(pods, indent=2) + "\n")
pg = snapshot.get("pg") or {}
(out / "postgres-runtime.json").write_text(json.dumps({
    "note": "pg_file_settings is not readable by pg_monitor; compare runtime value/source with the "
            "Cluster spec and pg_conf_load_time instead.",
    **pg,
}, indent=2, default=str) + "\n")
quorum = snapshot.get("failover_quorum") or {}
(out / "failover-quorum-status.json").write_text(json.dumps(quorum.get("status"), indent=2) + "\n")
PY
  kube -n "${NAMESPACE}" get events --sort-by=.lastTimestamp 2>/dev/null \
    | tail -n 100 > "${dir}/events.txt" || true
  local pod
  for pod in $(kube -n "${NAMESPACE}" get pods -l "${INSTANCE_SELECTOR}" \
      -o jsonpath='{.items[*].metadata.name}' 2>/dev/null || true); do
    # ERROR-level instance-manager/PostgreSQL lines only; drop anything that
    # mentions credentials.
    kube -n "${NAMESPACE}" logs "${pod}" -c postgres --tail=2000 2>/dev/null \
      | grep -E '"level":"error"|ERROR|FATAL|42704' \
      | grep -viE 'pass|secret|token' \
      | tail -n 100 > "${dir}/instance-manager-${pod}.log" || true
  done
}

section_start() {
  printf '\e[0Ksection_start:%s:%s[collapsed=true]\r\e[0K%s\n' "$(date +%s)" "$1" "$2"
}
section_end() {
  printf '\e[0Ksection_end:%s:%s\r\e[0K\n' "$(date +%s)" "$1"
}

if [[ "${MODE}" == "diagnostics" ]]; then
  collect_kubernetes || true
  collect_postgres || true
  build_snapshot || true
  write_diagnostics
  exit 0
fi

if [[ "${EXPECT_FROM}" == "git" ]]; then
  kubectl kustomize "${CNPG_DIR}/environments/dev" > "${TMP_DIR}/rendered.yaml"
fi
collect_kubernetes
collect_postgres
build_snapshot

set +e
if [[ "${EXPECT_FROM}" == "git" ]]; then
  python3 "${SCRIPTS_DIR}/cnpg_runtime_verify.py" --snapshot "${TMP_DIR}/snapshot.json" \
    --expect-from git --rendered "${TMP_DIR}/rendered.yaml" \
    --report "${REPORT_DIR}/${LABEL}-report.json"
else
  python3 "${SCRIPTS_DIR}/cnpg_runtime_verify.py" --snapshot "${TMP_DIR}/snapshot.json" \
    --expect-from live --report "${REPORT_DIR}/${LABEL}-report.json"
fi
verdict=$?
set -e

if [[ "${verdict}" -ne 0 ]]; then
  if [[ "${DIAGNOSE_ON_FAIL}" == "true" ]]; then
    section_start cnpg_diagnostics "CNPG diagnostics bundle"
    write_diagnostics
    section_end cnpg_diagnostics
  fi
  exit 1
fi
exit 0
