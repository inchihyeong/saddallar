#!/usr/bin/env bash
# Dev push guard: a single push must not make both the CNPG profile/topology
# and the Flyway migration mutation targets. The MR-stage infra isolation
# check is the first line of defence; this is the second, on the Dev push.
#
# Fails closed when the pushed range cannot be determined.
set -euo pipefail

BEFORE="${CI_COMMIT_BEFORE_SHA:-}"
AFTER="${CI_COMMIT_SHA:?CI_COMMIT_SHA is required}"

fail() {
  echo "$1" >&2
  exit 1
}

[[ -n "${BEFORE}" && ! "${BEFORE}" =~ ^0+$ ]] || \
  fail "Cannot determine the pushed range (CI_COMMIT_BEFORE_SHA is empty or all zeros); refusing DB mutations."
git cat-file -e "${BEFORE}^{commit}" 2>/dev/null || \
  fail "Commit ${BEFORE} is not in the clone; refusing DB mutations (GIT_DEPTH must be 0 for this job)."

# Mutation paths per side, generated from .gitlab/paths/components.yml
# (cnpg and flyway src/state/ci-own, without Flyway's app coupling).
PATHS_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)/.gitlab/paths/db-change-guard-paths.txt"
[[ -r "${PATHS_FILE}" ]] || fail "missing ${PATHS_FILE}; refusing DB mutations."

changed_in() {
  local section="$1" pattern
  local -a pathspecs=()
  while IFS= read -r pattern; do
    pathspecs+=(":(glob)${pattern}")
  done < <(awk -v section="[${section}]" '
    /^[[:space:]]*(#|$)/ { next }
    /^\[/ { active = ($0 == section); next }
    active { print }
  ' "${PATHS_FILE}")
  [[ "${#pathspecs[@]}" -gt 0 ]] || fail "no ${section} paths in ${PATHS_FILE}; refusing DB mutations."
  git diff --name-only "${BEFORE}" "${AFTER}" -- "${pathspecs[@]}" || \
    fail "could not diff ${BEFORE}..${AFTER}; refusing DB mutations."
}

cnpg_changes="$(changed_in cnpg)"
flyway_changes="$(changed_in flyway)"

if [[ -n "${cnpg_changes}" && -n "${flyway_changes}" ]]; then
  echo "CNPG profile/topology and Flyway migration changed in the same push:" >&2
  echo "--- CNPG" >&2
  printf '%s\n' "${cnpg_changes}" >&2
  echo "--- Flyway" >&2
  printf '%s\n' "${flyway_changes}" >&2
  fail "Refusing: ship the CNPG change and the migration in separate pipelines (cnpg-deploy and database-migrate will not run)."
fi
echo "DB change guard passed: CNPG and Flyway are not both mutation targets in this push."
