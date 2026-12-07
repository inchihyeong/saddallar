#!/usr/bin/env bash

# Deploys the Redis component from the complete runtime Kustomize graph.
set +xv
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
KUBE_NAMESPACE="${KUBE_NAMESPACE:-}"
DEPLOY_PROFILE="${DEPLOY_PROFILE:-}"

fail() {
  echo "$1" >&2
  exit 1
}

[[ -n "${KUBE_NAMESPACE}" ]] || fail "KUBE_NAMESPACE is required."

if [[ -z "${DEPLOY_PROFILE}" ]]; then
  DEPLOY_PROFILE="$(tr -d '\r\n' < "${REPO_ROOT}/k3s/ACTIVE_PROFILE")"
fi
case "${DEPLOY_PROFILE}" in
  low-cost|ha)
    ;;
  *)
    fail "Invalid deploy profile: ${DEPLOY_PROFILE}"
    ;;
esac

cd "${REPO_ROOT}"

RENDERED_RUNTIME=""
owns_generated_inputs=false

cleanup_redis_inputs() {
  local cleanup_status=0

  if [[ "${owns_generated_inputs}" == true ]]; then
    if "${SCRIPT_DIR}/cleanup-runtime-inputs.sh" "${DEPLOY_PROFILE}" >/dev/null; then
      owns_generated_inputs=false
    else
      cleanup_status=1
      echo "Generated runtime input cleanup failed." >&2
    fi
  fi

  if [[ -n "${RENDERED_RUNTIME}" ]]; then
    if rm -f -- "${RENDERED_RUNTIME}"; then
      RENDERED_RUNTIME=""
    else
      cleanup_status=1
      echo "Rendered runtime cleanup failed." >&2
    fi
  fi

  return "${cleanup_status}"
}

# The materializer owns partial-failure cleanup. This script registers its
# EXIT trap only after all three final files are materialized successfully.
"${SCRIPT_DIR}/materialize-runtime-inputs.sh" "${DEPLOY_PROFILE}"
owns_generated_inputs=true
trap cleanup_redis_inputs EXIT INT TERM
RENDERED_RUNTIME="$(mktemp)"

kustomize build "${REPO_ROOT}/k3s/runtime/overlays/${DEPLOY_PROFILE}" \
  > "${RENDERED_RUNTIME}"

REDIS_SELECTOR='saddallar.io/runtime-component=redis'
SELECTED_RESOURCES="$(kubectl apply \
  --dry-run=client \
  --validate=false \
  -f "${RENDERED_RUNTIME}" \
  -l "${REDIS_SELECTOR}" \
  -o name)"

selected_count=0
selected_secret_count=0
selected_deployment_count=0
selected_service_count=0
while IFS= read -r resource; do
  [[ -n "${resource}" ]] || continue
  selected_count=$((selected_count + 1))
  case "${resource}" in
    secret/saddallar-redis-secret-*|secret.v1/saddallar-redis-secret-*)
      selected_secret_count=$((selected_secret_count + 1))
      ;;
    deployment.apps/redis|deployment/redis)
      selected_deployment_count=$((selected_deployment_count + 1))
      ;;
    service/saddallar-redis|service.v1/saddallar-redis)
      selected_service_count=$((selected_service_count + 1))
      ;;
    *)
      echo "Redis selector selected an unexpected resource: ${resource}" >&2
      exit 1
      ;;
  esac
done <<< "${SELECTED_RESOURCES}"

if [[ "${selected_count}" -ne 3 \
  || "${selected_secret_count}" -ne 1 \
  || "${selected_deployment_count}" -ne 1 \
  || "${selected_service_count}" -ne 1 ]]; then
  echo "Redis selector must select exactly one Secret, Deployment, and Service." >&2
  exit 1
fi

kubectl apply \
  --validate=false \
  -f "${RENDERED_RUNTIME}" \
  -l "${REDIS_SELECTOR}"

kubectl -n "${KUBE_NAMESPACE}" rollout status \
  deployment/redis \
  --timeout=120s

REDIS_SECRET_NAME="$(kubectl -n "${KUBE_NAMESPACE}" get deployment redis \
  -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="REDIS_PASSWORD")].valueFrom.secretKeyRef.name}')"

case "${REDIS_SECRET_NAME}" in
  saddallar-redis-secret-*)
    ;;
  *)
    echo "Redis Deployment does not reference a hashed Redis Secret." >&2
    exit 1
    ;;
esac

kubectl -n "${KUBE_NAMESPACE}" get secret "${REDIS_SECRET_NAME}" -o name >/dev/null
echo "Redis generator deployment verified: ${REDIS_SECRET_NAME}"

cleanup_redis_inputs
trap - EXIT INT TERM
