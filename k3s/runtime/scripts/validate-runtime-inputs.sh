#!/usr/bin/env bash

# Pure runtime input validation. It has no Kubernetes dependency and never
# materializes, mutates, or prints the contents of its input files.
set +xv
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
BACKEND_CONFIG_FILE="${BACKEND_CONFIG_ENV_FILE:-${REPO_ROOT}/k3s/backend/env/prod.config.env}"
BACKEND_VALIDATOR="${REPO_ROOT}/k3s/backend/scripts/validate_env.py"
REDIS_VALIDATOR="${REPO_ROOT}/k3s/redis/scripts/validate_secret_env.py"
BACKEND_SECRET_FILE="${BACKEND_PROD_SECRET_ENV:-}"
REDIS_SECRET_FILE="${REDIS_PROD_SECRET_ENV:-}"

fail() {
  echo "$1" >&2
  exit 1
}

require_source_file() {
  local label="$1"
  local path="$2"
  local missing_message="$3"

  [[ -n "${path}" ]] || fail "${missing_message}"
  [[ ! -L "${path}" ]] || fail "File referenced by ${label} must not be a symlink."
  [[ -e "${path}" ]] || fail "File referenced by ${label} does not exist."
  [[ -f "${path}" ]] || fail "File referenced by ${label} is not a regular file."
  [[ -r "${path}" ]] || fail "File referenced by ${label} is not readable."
  [[ -s "${path}" ]] || fail "File referenced by ${label} is empty."
}

require_source_file \
  "BACKEND_CONFIG_ENV_FILE" \
  "${BACKEND_CONFIG_FILE}" \
  "Missing Backend config source: BACKEND_CONFIG_ENV_FILE"
require_source_file \
  "BACKEND_PROD_SECRET_ENV" \
  "${BACKEND_SECRET_FILE}" \
  "Missing required GitLab File variable: BACKEND_PROD_SECRET_ENV"
require_source_file \
  "REDIS_PROD_SECRET_ENV" \
  "${REDIS_SECRET_FILE}" \
  "Missing required GitLab File variable: REDIS_PROD_SECRET_ENV"

command -v python3 >/dev/null 2>&1 || fail "python3 is required for runtime validation."

python3 "${BACKEND_VALIDATOR}" \
  "${BACKEND_CONFIG_FILE}" \
  "${BACKEND_SECRET_FILE}"
python3 "${REDIS_VALIDATOR}" "${REDIS_SECRET_FILE}"

echo "Runtime inputs validated."
