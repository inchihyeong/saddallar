# shellcheck shell=bash
# Shared preamble for CNPG ops tasks (source; do not execute). Same context
# guard as deploy-cnpg.sh; no corrective action is ever automated.
set +xv
set -euo pipefail
umask 077

ROOT_DIR="${CI_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)}"
CNPG_DIR="${ROOT_DIR}/k3s/database/cloudnative-pg"
SCRIPTS_DIR="${CNPG_DIR}/scripts"
VERIFY_SCRIPT="${SCRIPTS_DIR}/verify-cnpg-runtime.sh"
REPORT_DIR="${ROOT_DIR}/cnpg-verify-report"
EXPECTED_CONTEXT="s15-fintech-finance-sub1/S15P21D103:runtime-dev"
KUBE_CONTEXT="${KUBE_CONTEXT:-}"
NAMESPACE="saddallar"
CLUSTER="saddallar-db"
INSTANCE_SELECTOR="cnpg.io/cluster=${CLUSTER},cnpg.io/podRole=instance"
POLL_INTERVAL_SECONDS="${CNPG_POLL_INTERVAL_SECONDS:-10}"

fail() {
  echo "$1" >&2
  exit 1
}

for command_name in kubectl python3; do
  command -v "${command_name}" >/dev/null || fail "${command_name} is required."
done
[[ "${KUBE_CONTEXT}" == "${EXPECTED_CONTEXT}" ]] || fail "Refusing ops task outside runtime-dev Agent context."
[[ "${KUBE_NAMESPACE:-saddallar}" == "${NAMESPACE}" ]] || fail "Refusing ops task outside namespace saddallar."
[[ "$(kubectl config current-context)" == "${KUBE_CONTEXT}" ]] || fail "kubectl current context does not match runtime-dev."
[[ "${POLL_INTERVAL_SECONDS}" =~ ^[1-9][0-9]*$ ]] || fail "CNPG_POLL_INTERVAL_SECONDS must be a positive integer."

kube() {
  kubectl --context "${KUBE_CONTEXT}" "$@"
}

TMP_DIR="$(mktemp -d)"
trap 'rm -rf -- "${TMP_DIR}"' EXIT
mkdir -p "${REPORT_DIR}"

# shellcheck source=cnpg-runtime-wait.sh
source "${SCRIPTS_DIR}/cnpg-runtime-wait.sh"

ops_can_i() {
  local verb="$1" resource="$2" result
  local -a extra=()
  if [[ "${resource}" == */* ]]; then
    extra=(--subresource="${resource#*/}")
    resource="${resource%%/*}"
  fi
  result="$(kube auth can-i "${verb}" "${resource}" "${extra[@]}" -n "${NAMESPACE}")"
  [[ "${result}" == "yes" ]] || fail "Agent RBAC lacks ${verb} permission for ${resource}${extra[*]:+ ${extra[*]}}."
}

ops_get_cluster() {
  kube -n "${NAMESPACE}" get cluster "${CLUSTER}" -o json > "$1" || fail "Cluster ${CLUSTER} was not found."
}

ops_hibernated() {
  python3 "${SCRIPTS_DIR}/cnpg_profiles.py" hibernated "$1"
}

section_start() {
  printf '\e[0Ksection_start:%s:%s[collapsed=false]\r\e[0K%s\n' "$(date +%s)" "$1" "$2"
}
section_end() {
  printf '\e[0Ksection_end:%s:%s\r\e[0K\n' "$(date +%s)" "$1"
}
