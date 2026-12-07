#!/usr/bin/env bash
# Read-only Flyway schema version check.
#
#   verify-schema-version.sh [--label=NAME] [--report-dir=DIR]
#
# Reads flyway_schema_history in the saddallar database as saddallar_monitor
# (shared collector Job, pg-collector.sh) and passes only when the successful
# versioned migrations equal database/migrations and no row failed. Used as
# the db-schema-check gate before backend-deploy/mcp-deploy and as the
# database-migrate post-check. It never writes to the database or cluster.
set +xv
set -euo pipefail
umask 077

ROOT_DIR="${CI_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../../.." && pwd)"
EXPECTED_CONTEXT="s15-fintech-finance-sub1/S15P21D103:runtime-dev"
KUBE_CONTEXT="${KUBE_CONTEXT:-}"
NAMESPACE="saddallar"
DATABASE="saddallar"
REPORT_DIR="${ROOT_DIR}/cnpg-verify-report"
LABEL="schema-check"

for arg in "$@"; do
  case "${arg}" in
    --label=?*) LABEL="${arg#--label=}" ;;
    --report-dir=?*) REPORT_DIR="${arg#--report-dir=}" ;;
    *) echo "Unknown argument: ${arg}" >&2; exit 2 ;;
  esac
done
[[ "${LABEL}" =~ ^[a-z0-9-]+$ ]] || { echo "--label must match [a-z0-9-]+" >&2; exit 2; }

fail() {
  echo "$1" >&2
  exit 1
}

for command_name in kubectl python3; do
  command -v "${command_name}" >/dev/null || fail "${command_name} is required."
done
[[ "${KUBE_CONTEXT}" == "${EXPECTED_CONTEXT}" ]] || fail "Refusing schema check outside runtime-dev Agent context."
[[ "${KUBE_NAMESPACE:-saddallar}" == "${NAMESPACE}" ]] || fail "Refusing schema check outside namespace saddallar."
[[ "$(kubectl config current-context)" == "${KUBE_CONTEXT}" ]] || fail "kubectl current context does not match runtime-dev."

kube() {
  kubectl --context "${KUBE_CONTEXT}" "$@"
}

TMP_DIR="$(mktemp -d)"
# shellcheck source=../../cloudnative-pg/scripts/pg-collector.sh
source "${REPO_ROOT}/k3s/database/cloudnative-pg/scripts/pg-collector.sh"
cleanup() {
  pg_collector_cleanup
  rm -rf -- "${TMP_DIR}"
}
trap cleanup EXIT INT TERM
mkdir -p "${REPORT_DIR}"

[[ "$(kube auth can-i get clusters.postgresql.cnpg.io -n "${NAMESPACE}")" == "yes" ]] || \
  fail "Schema check RBAC lacks get permission for clusters.postgresql.cnpg.io."
kube -n "${NAMESPACE}" get cluster saddallar-db -o json > "${TMP_DIR}/cluster.json" || \
  fail "Could not read Cluster saddallar-db."
[[ "$(python3 "${REPO_ROOT}/k3s/database/cloudnative-pg/scripts/cnpg_profiles.py" hibernated "${TMP_DIR}/cluster.json")" == "false" ]] || \
  fail "Cluster saddallar-db is hibernated (cnpg.io/hibernation); run the ops pipeline OPS_TASK=cnpg-resume first."
pg_collector_preflight
pg_collect flyway-schema "${DATABASE}" "${REPO_ROOT}/k3s/database/flyway/sql/flyway-history.sql" "${TMP_DIR}/history.json"

python3 "${SCRIPT_DIR}/flyway_schema_check.py" \
  --collected "${TMP_DIR}/history.json" \
  --migrations "${REPO_ROOT}/database/migrations" \
  --report "${REPORT_DIR}/${LABEL}-schema-report.json" \
  --label "${LABEL}"
