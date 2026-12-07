#!/usr/bin/env bash

# Copies one AI service's Git-tracked config and GitLab File Variable secret
# into a Kustomize-only .generated directory. It never evaluates either file.
set +xv
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
SERVICE="${1:-}"
DEPLOY_PROFILE="${2:-}"

fail() {
  echo "$1" >&2
  exit 1
}

case "${SERVICE}" in
  agent-server)
    SECRET_VARIABLE="AGENT_PROD_SECRET_ENV"
    ;;
  mcp-server)
    SECRET_VARIABLE="MCP_PROD_SECRET_ENV"
    ;;
  *)
    fail "Unsupported AI runtime service."
    ;;
esac

case "${DEPLOY_PROFILE}" in
  low-cost|ha)
    ;;
  *)
    fail "Invalid deploy profile."
    ;;
esac

CONFIG_SOURCE="${AI_RUNTIME_CONFIG_ENV_FILE:-${REPO_ROOT}/k3s/${SERVICE}/env/prod.config.env}"
SECRET_SOURCE="${!SECRET_VARIABLE:-}"
OVERLAY_DIR="${REPO_ROOT}/k3s/${SERVICE}/overlays/${DEPLOY_PROFILE}"
GENERATED_DIR="${OVERLAY_DIR}/.generated"
STAGING_DIR=""

require_file() {
  local path="$1"
  local description="$2"

  [[ -n "${path}" ]] || fail "Missing required GitLab File variable: ${description}"
  [[ ! -L "${path}" && -f "${path}" && -r "${path}" && -s "${path}" ]] || \
    fail "File referenced by ${description} is missing, unsafe, unreadable, or empty."
}

validate_secret_contract() {
  local line key value line_number=0
  local agent_key_seen=false
  local mcp_live=false
  local mcp_database_seen=false
  local mcp_redis_seen=false
  local mcp_key_seen=false
  declare -A seen=()

  if [[ "${SERVICE}" == "mcp-server" ]] && grep -Eq '^MCP_MODE=live$' "${CONFIG_SOURCE}"; then
    mcp_live=true
  fi

  while IFS= read -r line || [[ -n "${line}" ]]; do
    line_number=$((line_number + 1))
    [[ "${line}" != *$'\r' ]] || fail "Secret file must use LF line endings."
    [[ "${line}" != $'\xEF\xBB\xBF'* ]] || fail "Secret file must not contain a UTF-8 BOM."
    [[ -z "${line}" || "${line}" == \#* ]] && continue
    [[ "${line}" == *=* ]] || fail "Secret file contains an invalid entry."

    key="${line%%=*}"
    value="${line#*=}"
    [[ -n "${key}" && -n "${value}" ]] || fail "Secret file contains an empty key or value."
    [[ "${key}" =~ ^[A-Z][A-Z0-9_]*$ ]] || fail "Secret file contains an invalid key."
    [[ -z "${seen[${key}]:-}" ]] || fail "Secret file contains a duplicate key."
    seen["${key}"]=1
    [[ "${value}" != *'<'*'>'* && "${value}" != *'${'* && "${value}" != \"* && "${value}" != \'* ]] || \
      fail "Secret file contains an unsafe placeholder or quote form."

    case "${SERVICE}:${key}" in
      agent-server:GMS_API_KEY)
        agent_key_seen=true
        ;;
      mcp-server:DATABASE_URL)
        mcp_database_seen=true
        ;;
      mcp-server:REDIS_URL)
        mcp_redis_seen=true
        ;;
      mcp-server:APPKEY_ENC_KEY_V*)
        [[ "${key}" =~ ^APPKEY_ENC_KEY_V[1-9][0-9]*$ ]] || \
          fail "MCP secret file contains an invalid encryption key name."
        mcp_key_seen=true
        ;;
      *)
        fail "Secret file contains an unsupported key for this service."
        ;;
    esac
  done < "${SECRET_SOURCE}"

  if [[ "${SERVICE}" == "agent-server" && "${agent_key_seen}" != true ]]; then
    fail "Agent secret file must contain GMS_API_KEY."
  fi
  if [[ "${SERVICE}" == "mcp-server" && "${mcp_live}" == true \
    && ( "${mcp_database_seen}" != true || "${mcp_redis_seen}" != true || "${mcp_key_seen}" != true ) ]]; then
    fail "Live MCP secret file must contain DATABASE_URL, REDIS_URL, and APPKEY_ENC_KEY_V<n>."
  fi
}

cleanup_staging() {
  [[ -n "${STAGING_DIR}" ]] || return
  rm -f -- "${STAGING_DIR}/prod.config.env" "${STAGING_DIR}/prod.secret.env"
  rmdir "${STAGING_DIR}" 2>/dev/null || true
}

require_file "${CONFIG_SOURCE}" "AI runtime config source"
require_file "${SECRET_SOURCE}" "${SECRET_VARIABLE}"
[[ -d "${OVERLAY_DIR}" && ! -L "${OVERLAY_DIR}" ]] || fail "AI runtime overlay directory is missing or unsafe."
[[ ! -e "${GENERATED_DIR}" && ! -L "${GENERATED_DIR}" ]] || \
  fail "Generated AI runtime inputs already exist. Run cleanup before materializing again."
validate_secret_contract

STAGING_DIR="$(mktemp -d "${OVERLAY_DIR}/.generated.tmp.XXXXXX")"
chmod 700 "${STAGING_DIR}"
trap cleanup_staging EXIT INT TERM

cp -- "${CONFIG_SOURCE}" "${STAGING_DIR}/prod.config.env"
cp -- "${SECRET_SOURCE}" "${STAGING_DIR}/prod.secret.env"
chmod 600 "${STAGING_DIR}/prod.config.env" "${STAGING_DIR}/prod.secret.env"

mv -- "${STAGING_DIR}" "${GENERATED_DIR}"
STAGING_DIR=""
trap - EXIT INT TERM

echo "AI runtime inputs materialized for service: ${SERVICE}"
