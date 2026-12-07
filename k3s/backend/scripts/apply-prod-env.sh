#!/usr/bin/env bash

# Break-glass/manual recovery only. Normal deployment validates GitLab File
# variables, then will use generated Kustomize resources after G-4/G-5.
set +xv
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
BACKEND_SECRET_FILE="${REPO_ROOT}/k3s/backend/env/prod.secret.env"
REDIS_SECRET_FILE="${REPO_ROOT}/k3s/redis/env/prod.secret.env"
SYNC_SCRIPT="${REPO_ROOT}/k3s/runtime/scripts/sync-runtime-config.sh"

fail() {
  echo "$1" >&2
  exit 1
}

for file_path in "${BACKEND_SECRET_FILE}" "${REDIS_SECRET_FILE}"; do
  if [[ ! -f "${file_path}" ]]; then
    fail "Missing local break-glass secret file: $(basename "${file_path}")"
  fi
done

[[ -n "${KUBE_CONTEXT:-}" ]] || fail "KUBE_CONTEXT must explicitly name the intended runtime cluster context."

export BACKEND_PROD_SECRET_ENV="${BACKEND_SECRET_FILE}"
export REDIS_PROD_SECRET_ENV="${REDIS_SECRET_FILE}"
"${SYNC_SCRIPT}"

echo "Break-glass reconciliation complete. Existing Pods keep their old environment; perform an approved rollout separately."
