#!/usr/bin/env bash

# Retains the live generated runtime references and a bounded history for
# rollback. It never touches stable-name resources or unrelated namespace data.
set +xv
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
KUBE_NAMESPACE="${KUBE_NAMESPACE:-}"
MODE="dry-run"
POLICY_FILE="${RUNTIME_PRUNING_POLICY_FILE:-${REPO_ROOT}/k3s/runtime/pruning/policy.env}"

fail() {
  echo "$1" >&2
  exit 1
}

[[ -n "${KUBE_NAMESPACE}" ]] || fail "KUBE_NAMESPACE is required."

case "${1:-}" in
  "")
    ;;
  --dry-run)
    MODE="dry-run"
    ;;
  --apply)
    MODE="apply"
    ;;
  *)
    fail "Usage: prune-runtime-generations.sh [--dry-run|--apply]"
    ;;
esac
[[ "$#" -le 1 ]] || fail "Usage: prune-runtime-generations.sh [--dry-run|--apply]"

[[ ! -L "${POLICY_FILE}" ]] || fail "Pruning policy must not be a symlink."
[[ -f "${POLICY_FILE}" && -r "${POLICY_FILE}" ]] || fail "Pruning policy is missing or unreadable."

RUNTIME_GENERATION_HISTORY=""
policy_seen=false
while IFS= read -r line || [[ -n "${line}" ]]; do
  [[ "${line}" != *$'\r'* ]] || fail "Pruning policy must use LF line endings."
  [[ -z "${line}" || "${line}" == \#* ]] && continue
  [[ "${line}" == *=* ]] || fail "Invalid pruning policy line."
  key="${line%%=*}"
  value="${line#*=}"
  [[ "${key}" == "RUNTIME_GENERATION_HISTORY" ]] || fail "Unknown pruning policy key: ${key}"
  [[ "${policy_seen}" == false ]] || fail "Duplicate pruning policy key: ${key}"
  [[ "${value}" =~ ^[0-9]+$ ]] || fail "RUNTIME_GENERATION_HISTORY must be an integer."
  RUNTIME_GENERATION_HISTORY="${value}"
  policy_seen=true
done < "${POLICY_FILE}"
[[ "${policy_seen}" == true ]] || fail "RUNTIME_GENERATION_HISTORY is missing."
(( RUNTIME_GENERATION_HISTORY <= 10 )) || fail "RUNTIME_GENERATION_HISTORY exceeds the safe limit of 10."

declare -a PLAN_LINES=()
declare -a DELETE_KINDS=()
declare -a DELETE_NAMES=()

read_single_ref() {
  local resource="$1"
  local jsonpath="$2"
  local output_name="$3"
  local raw
  local line
  local -a refs=()

  if ! raw="$(kubectl -n "${KUBE_NAMESPACE}" get deployment "${resource}" \
    -o "jsonpath=${jsonpath}" 2>/dev/null)"; then
    fail "Unable to read live Deployment/${resource} reference."
  fi
  while IFS= read -r line; do
    [[ -n "${line}" ]] && refs+=("${line}")
  done <<< "${raw}"
  [[ "${#refs[@]}" -eq 1 ]] || fail "Deployment/${resource} has an unexpected reference count."
  printf -v "${output_name}" '%s' "${refs[0]}"
}

CURRENT_BACKEND_CONFIG_NAME=""
CURRENT_BACKEND_SECRET_NAME=""
CURRENT_BACKEND_REDIS_SECRET_NAME=""
CURRENT_REDIS_SECRET_NAME=""
read_single_ref backend \
  '{range .spec.template.spec.containers[?(@.name=="backend")].envFrom[*]}{.configMapRef.name}{"\n"}{end}' \
  CURRENT_BACKEND_CONFIG_NAME
read_single_ref backend \
  '{range .spec.template.spec.containers[?(@.name=="backend")].envFrom[*]}{.secretRef.name}{"\n"}{end}' \
  CURRENT_BACKEND_SECRET_NAME
read_single_ref backend \
  '{range .spec.template.spec.containers[?(@.name=="backend")].env[?(@.name=="SPRING_DATA_REDIS_PASSWORD")]}{.valueFrom.secretKeyRef.name}{"\n"}{end}' \
  CURRENT_BACKEND_REDIS_SECRET_NAME
read_single_ref redis \
  '{range .spec.template.spec.containers[?(@.name=="redis")].env[?(@.name=="REDIS_PASSWORD")]}{.valueFrom.secretKeyRef.name}{"\n"}{end}' \
  CURRENT_REDIS_SECRET_NAME

case "${CURRENT_BACKEND_CONFIG_NAME}" in
  saddallar-backend-config-*)
    ;;
  *)
    fail "Backend Deployment does not reference a hashed Backend ConfigMap."
    ;;
esac
case "${CURRENT_BACKEND_SECRET_NAME}" in
  saddallar-backend-secret-*)
    ;;
  *)
    fail "Backend Deployment does not reference a hashed Backend Secret."
    ;;
esac
case "${CURRENT_BACKEND_REDIS_SECRET_NAME}" in
  saddallar-redis-secret-*)
    ;;
  *)
    fail "Backend Deployment does not reference a hashed Redis Secret."
    ;;
esac
case "${CURRENT_REDIS_SECRET_NAME}" in
  saddallar-redis-secret-*)
    ;;
  *)
    fail "Redis Deployment does not reference a hashed Redis Secret."
    ;;
esac
[[ "${CURRENT_BACKEND_REDIS_SECRET_NAME}" == "${CURRENT_REDIS_SECRET_NAME}" ]] || \
  fail "Backend and Redis reference different Redis Secret generations."

check_current_exists() {
  local kind="$1"
  local name="$2"
  if ! kubectl -n "${KUBE_NAMESPACE}" get "${kind}" "${name}" -o name >/dev/null 2>&1; then
    fail "Current ${kind}/${name} does not exist."
  fi
}

check_current_exists configmap "${CURRENT_BACKEND_CONFIG_NAME}"
check_current_exists secret "${CURRENT_BACKEND_SECRET_NAME}"
check_current_exists secret "${CURRENT_REDIS_SECRET_NAME}"

collect_family() {
  local kind="$1"
  local component="$2"
  local prefix="$3"
  local current_name="$4"
  local display_kind="$5"
  local listed resource name label timestamp record
  local current_seen=false
  local history_count=0
  local -a records=()
  local -a sorted_records=()
  declare -A seen_names=()

  if ! listed="$(kubectl -n "${KUBE_NAMESPACE}" get "${kind}" \
    -l "saddallar.io/runtime-component=${component}" -o name 2>/dev/null)"; then
    fail "Unable to list ${display_kind} runtime generations."
  fi

  while IFS= read -r resource; do
    [[ -n "${resource}" ]] || continue
    case "${resource}" in
      "${kind}/"*)
        name="${resource#*/}"
        ;;
      "${kind}.v1/"*)
        name="${resource#*/}"
        ;;
      *)
        fail "Unexpected ${display_kind} list result: ${resource}"
        ;;
    esac

    case "${name}" in
      "${prefix}"*)
        ;;
      *)
        continue
        ;;
    esac
    [[ -z "${seen_names[${name}]+x}" ]] || fail "Duplicate ${display_kind}/${name} in candidate list."
    seen_names["${name}"]=1

    if ! label="$(kubectl -n "${KUBE_NAMESPACE}" get "${kind}" "${name}" \
      -o 'go-template={{ index .metadata.labels "saddallar.io/runtime-component" }}' \
      2>/dev/null)"; then
      fail "Unable to validate label for ${display_kind}/${name}."
    fi
    [[ "${label}" == "${component}" ]] || fail "Runtime component label mismatch for ${display_kind}/${name}."

    if ! timestamp="$(kubectl -n "${KUBE_NAMESPACE}" get "${kind}" "${name}" \
      -o 'jsonpath={.metadata.creationTimestamp}' 2>/dev/null)"; then
      fail "Unable to read creationTimestamp for ${display_kind}/${name}."
    fi
    [[ "${timestamp}" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})$ ]] || \
      fail "Invalid creationTimestamp for ${display_kind}/${name}."

    record="${timestamp}|${name}"
    records+=("${record}")
    [[ "${name}" == "${current_name}" ]] && current_seen=true
  done <<< "${listed}"

  [[ "${current_seen}" == true ]] || fail "Current ${display_kind}/${current_name} is not a labeled candidate."

  if ((${#records[@]} > 0)); then
    mapfile -t sorted_records < <(
      printf '%s\n' "${records[@]}" | LC_ALL=C sort -t '|' -k1,1r -k2,2r
    )
  fi

  for record in "${sorted_records[@]}"; do
    name="${record#*|}"
    if [[ "${name}" == "${current_name}" ]]; then
      PLAN_LINES+=("KEEP current ${display_kind}/${name}")
    elif ((history_count < RUNTIME_GENERATION_HISTORY)); then
      PLAN_LINES+=("KEEP history ${display_kind}/${name}")
      history_count=$((history_count + 1))
    else
      PLAN_LINES+=("PRUNE ${display_kind}/${name}")
      DELETE_KINDS+=("${kind}")
      DELETE_NAMES+=("${name}")
    fi
  done
}

collect_family configmap backend \
  saddallar-backend-config- "${CURRENT_BACKEND_CONFIG_NAME}" ConfigMap
collect_family secret backend \
  saddallar-backend-secret- "${CURRENT_BACKEND_SECRET_NAME}" Secret
collect_family secret redis \
  saddallar-redis-secret- "${CURRENT_REDIS_SECRET_NAME}" Secret

for index in "${!DELETE_NAMES[@]}"; do
  candidate="${DELETE_NAMES[${index}]}"
  if [[ "${candidate}" == "${CURRENT_BACKEND_CONFIG_NAME}" \
    || "${candidate}" == "${CURRENT_BACKEND_SECRET_NAME}" \
    || "${candidate}" == "${CURRENT_REDIS_SECRET_NAME}" ]]; then
    fail "Delete plan contains a currently referenced generation."
  fi
done

for plan_line in "${PLAN_LINES[@]}"; do
  echo "${plan_line}"
done

if [[ "${MODE}" == "dry-run" ]]; then
  echo "Runtime generation pruning dry-run: ${#DELETE_NAMES[@]} candidate(s)."
  exit 0
fi

for index in "${!DELETE_NAMES[@]}"; do
  kind="${DELETE_KINDS[${index}]}"
  name="${DELETE_NAMES[${index}]}"
  echo "PRUNE ${kind}/${name}"
  kubectl -n "${KUBE_NAMESPACE}" delete "${kind}" "${name}"
done

echo "Runtime generation pruning applied: ${#DELETE_NAMES[@]} candidate(s)."
