#!/usr/bin/env bash

# Removes only generated AI runtime inputs owned by a completed CI job or test.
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
  agent-server|mcp-server)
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

GENERATED_DIR="${REPO_ROOT}/k3s/${SERVICE}/overlays/${DEPLOY_PROFILE}/.generated"
if [[ ! -e "${GENERATED_DIR}" && ! -L "${GENERATED_DIR}" ]]; then
  exit 0
fi
[[ -d "${GENERATED_DIR}" && ! -L "${GENERATED_DIR}" ]] || \
  fail "Generated AI runtime directory is unsafe."

rm -f -- "${GENERATED_DIR}/prod.config.env" "${GENERATED_DIR}/prod.secret.env"
rmdir "${GENERATED_DIR}"
