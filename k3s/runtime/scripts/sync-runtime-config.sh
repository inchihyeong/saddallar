#!/usr/bin/env bash

# Break-glass/manual recovery only. Normal deployment validates GitLab File
# variables and later uses generated Kustomize resources; it never calls this
# stable-name reconcile script.
set +xv
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
BACKEND_CONFIG_FILE="${BACKEND_CONFIG_ENV_FILE:-${REPO_ROOT}/k3s/backend/env/prod.config.env}"
RUNTIME_VALIDATOR="${SCRIPT_DIR}/validate-runtime-inputs.sh"
NAMESPACE="${KUBE_NAMESPACE:-saddallar}"

fail() {
  echo "$1" >&2
  exit 1
}

# Validate first without Kubernetes access. This reuses the shared pure gate
# and keeps backend/Redis validator rules in one place.
"${RUNTIME_VALIDATOR}"
[[ -n "${KUBE_CONTEXT:-}" ]] || \
  fail "KUBE_CONTEXT must explicitly name the intended runtime cluster context."
command -v kubectl >/dev/null 2>&1 || fail "kubectl is required."

kube=(kubectl --context "${KUBE_CONTEXT}" --namespace "${NAMESPACE}")
"${kube[@]}" config get-contexts "${KUBE_CONTEXT}" -o name | \
  grep -Fxq -- "${KUBE_CONTEXT}" || fail "KUBE_CONTEXT was not found in kubeconfig."

# Suppress generated Secret YAML and kubectl diagnostics. With pipefail, a
# generation or apply error fails the job; a rerun reconciles all resources.
if ! "${kube[@]}" create configmap saddallar-backend-config \
  --from-env-file="${BACKEND_CONFIG_FILE}" --dry-run=client -o yaml 2>/dev/null | \
  "${kube[@]}" apply -f - >/dev/null 2>&1; then
  fail "ConfigMap reconciliation failed before Backend rollout."
fi
echo "ConfigMap reconciled: saddallar-backend-config"

if ! "${kube[@]}" create secret generic saddallar-backend-secret \
  --from-env-file="${BACKEND_PROD_SECRET_ENV}" --dry-run=client -o yaml 2>/dev/null | \
  "${kube[@]}" apply -f - >/dev/null 2>&1; then
  fail "Backend Secret reconciliation failed before application deployment."
fi
echo "Secret reconciled: saddallar-backend-secret"

if ! "${kube[@]}" create secret generic saddallar-redis-secret \
  --from-env-file="${REDIS_PROD_SECRET_ENV}" --dry-run=client -o yaml 2>/dev/null | \
  "${kube[@]}" apply -f - >/dev/null 2>&1; then
  fail "Redis Secret reconciliation failed before Redis deployment."
fi
echo "Secret reconciled: saddallar-redis-secret"
