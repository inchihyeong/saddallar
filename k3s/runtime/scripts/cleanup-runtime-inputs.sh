#!/usr/bin/env bash

# Removes only the three known runtime generator inputs and their known
# temporary siblings. It is deliberately idempotent and does not recurse.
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

[[ "$#" -eq 1 ]] || fail "Usage: cleanup-runtime-inputs.sh <low-cost|ha>"

generated_dir="${REPO_ROOT}/k3s/runtime/overlays/${profile}/.generated"
if [[ -L "${generated_dir}" ]]; then
  fail "Generated runtime input directory must not be a symlink."
fi
if [[ ! -e "${generated_dir}" ]]; then
  echo "Runtime input cleanup complete for profile: ${profile}"
  exit 0
fi
if [[ ! -d "${generated_dir}" ]]; then
  fail "Generated runtime input path is not a directory."
fi

targets=(
  "${generated_dir}/backend.config.env"
  "${generated_dir}/backend.secret.env"
  "${generated_dir}/redis.secret.env"
  "${generated_dir}/.backend.config.env.tmp"
  "${generated_dir}/.backend.secret.env.tmp"
  "${generated_dir}/.redis.secret.env.tmp"
)

for target in "${targets[@]}"; do
  [[ ! -L "${target}" ]] || fail "Generated runtime input file must not be a symlink."
done

rm -f -- "${targets[@]}"
rmdir "${generated_dir}" 2>/dev/null || true

echo "Runtime input cleanup complete for profile: ${profile}"
