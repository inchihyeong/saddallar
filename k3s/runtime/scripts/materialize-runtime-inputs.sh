#!/usr/bin/env bash

# Copies Git-managed config and GitLab File-variable paths into one runtime
# overlay. It intentionally does not parse or validate env-file contents.
set +xv
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"

fail() {
  echo "$1" >&2
  exit 1
}

profile="${1:-}"
case "${profile}" in
  low-cost|ha)
    ;;
  *)
    fail "Invalid runtime profile. Supported profiles: low-cost, ha."
    ;;
esac

[[ "$#" -eq 1 ]] || fail "Usage: materialize-runtime-inputs.sh <low-cost|ha>"

config_source="${BACKEND_CONFIG_ENV_FILE:-${REPO_ROOT}/k3s/backend/env/prod.config.env}"
backend_secret_source="${BACKEND_PROD_SECRET_ENV:-}"
redis_secret_source="${REDIS_PROD_SECRET_ENV:-}"
generated_dir="${REPO_ROOT}/k3s/runtime/overlays/${profile}/.generated"

require_source_file() {
  local label="$1"
  local path="$2"

  [[ -n "${path}" ]] || fail "Missing required File variable: ${label}"
  [[ ! -L "${path}" ]] || fail "File referenced by ${label} must not be a symlink."
  [[ -e "${path}" ]] || fail "File referenced by ${label} does not exist."
  [[ -f "${path}" ]] || fail "File referenced by ${label} is not a regular file."
  [[ -r "${path}" ]] || fail "File referenced by ${label} is not readable."
  [[ -s "${path}" ]] || fail "File referenced by ${label} is empty."
}

require_source_file "BACKEND_CONFIG_ENV_FILE" "${config_source}"
require_source_file "BACKEND_PROD_SECRET_ENV" "${backend_secret_source}"
require_source_file "REDIS_PROD_SECRET_ENV" "${redis_secret_source}"

if [[ -L "${generated_dir}" ]]; then
  fail "Generated runtime input directory must not be a symlink."
fi
if [[ -e "${generated_dir}" && ! -d "${generated_dir}" ]]; then
  fail "Generated runtime input path is not a directory."
fi

final_config="${generated_dir}/backend.config.env"
final_backend_secret="${generated_dir}/backend.secret.env"
final_redis_secret="${generated_dir}/redis.secret.env"
tmp_config="${generated_dir}/.backend.config.env.tmp"
tmp_backend_secret="${generated_dir}/.backend.secret.env.tmp"
tmp_redis_secret="${generated_dir}/.redis.secret.env.tmp"

for target in \
  "${final_config}" \
  "${final_backend_secret}" \
  "${final_redis_secret}" \
  "${tmp_config}" \
  "${tmp_backend_secret}" \
  "${tmp_redis_secret}"; do
  if [[ -e "${target}" || -L "${target}" ]]; then
    fail "Generated runtime inputs already exist. Run cleanup before materializing again."
  fi
done

created_directory=false
if [[ ! -d "${generated_dir}" ]]; then
  mkdir -m 700 "${generated_dir}"
  created_directory=true
else
  chmod 700 "${generated_dir}"
fi

completed=false
cleanup_partial() {
  if [[ "${completed}" == true ]]; then
    return
  fi

  rm -f \
    "${tmp_config}" \
    "${tmp_backend_secret}" \
    "${tmp_redis_secret}" \
    "${final_config}" \
    "${final_backend_secret}" \
    "${final_redis_secret}"

  if [[ "${created_directory}" == true ]]; then
    rmdir "${generated_dir}" 2>/dev/null || true
  fi
}
trap cleanup_partial EXIT INT TERM

# cp without -p preserves source bytes but never copies permissive source modes.
cp -- "${config_source}" "${tmp_config}"
cp -- "${backend_secret_source}" "${tmp_backend_secret}"
cp -- "${redis_secret_source}" "${tmp_redis_secret}"
chmod 600 "${tmp_config}" "${tmp_backend_secret}" "${tmp_redis_secret}"

# All source copies succeeded before any final file is introduced.
mv -- "${tmp_config}" "${final_config}"
mv -- "${tmp_backend_secret}" "${final_backend_secret}"
mv -- "${tmp_redis_secret}" "${final_redis_secret}"
completed=true
trap - EXIT INT TERM

echo "Runtime inputs materialized for profile: ${profile}"
