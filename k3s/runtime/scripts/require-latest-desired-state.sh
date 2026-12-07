#!/usr/bin/env bash
# require-latest-desired-state.sh <job-name>
#
# Refuses to deploy from an outdated pipeline. GitLab's "Prevent outdated
# deployment jobs" only compares against the environment's last successful
# deployment, so an old pipeline's manual job still runs when nothing newer
# was deployed to that environment, or when an older commit became runnable
# later than a newer one. This guard compares the job's desired-state paths
# (.gitlab/paths/desired-state-paths.txt, generated from components.yml by
# ci_paths.py) between CI_COMMIT_SHA and the
# current tip of Dev and fails if any of them changed since. It reads Git only
# and runs before any Kubernetes call. Every uncertainty fails closed (exit 1);
# a certain "superseded by a newer commit" exits 3 (Phase 7).
set +xv
set -euo pipefail

JOB_NAME="${1:-}"
ROOT_DIR="${CI_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
# Paths come from this script's own checkout (the same commit as CI_COMMIT_SHA).
PATHS_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)/.gitlab/paths/desired-state-paths.txt"
DEPLOY_BRANCH="Dev"
SUPERSEDED_EXIT_CODE=3
TIP_REF="refs/desired-state-guard/${DEPLOY_BRANCH}"

fail() {
  echo "Latest desired-state guard: $1" >&2
  exit 1
}

[[ -n "${JOB_NAME}" ]] || fail "usage: require-latest-desired-state.sh <job-name>"
[[ -n "${CI_COMMIT_SHA:-}" ]] || fail "CI_COMMIT_SHA is required."
command -v git >/dev/null || fail "git is required."
[[ -r "${PATHS_FILE}" ]] || fail "missing ${PATHS_FILE}."

mapfile -t PATTERNS < <(
  awk -v section="[${JOB_NAME}]" '
    /^[[:space:]]*(#|$)/ { next }
    /^\[/ { active = ($0 == section); next }
    active { print }
  ' "${PATHS_FILE}"
)
[[ "${#PATTERNS[@]}" -gt 0 ]] || fail "no desired-state paths are defined for job ${JOB_NAME}."

cd "${ROOT_DIR}"
# The job container user may differ from the checkout owner.
git config --global --add safe.directory "${ROOT_DIR}" >/dev/null 2>&1 || true
git cat-file -e "${CI_COMMIT_SHA}^{commit}" 2>/dev/null || fail "commit ${CI_COMMIT_SHA} is not in the checkout."

if ! git fetch --quiet --no-tags --depth=1 origin "+refs/heads/${DEPLOY_BRANCH}:${TIP_REF}"; then
  fail "could not fetch origin/${DEPLOY_BRANCH}; refusing to deploy without knowing the latest desired state."
fi
TIP_SHA="$(git rev-parse --verify "${TIP_REF}^{commit}")" || fail "could not resolve origin/${DEPLOY_BRANCH}."

if [[ "${TIP_SHA}" == "${CI_COMMIT_SHA}" ]]; then
  echo "Latest desired-state guard: ${JOB_NAME} runs at the tip of ${DEPLOY_BRANCH} (${TIP_SHA})."
  exit 0
fi

PATHSPECS=()
for pattern in "${PATTERNS[@]}"; do
  PATHSPECS+=(":(glob)${pattern}")
done
CHANGED="$(git diff --name-only "${CI_COMMIT_SHA}" "${TIP_SHA}" -- "${PATHSPECS[@]}")" || \
  fail "could not compare ${CI_COMMIT_SHA} with ${DEPLOY_BRANCH} tip ${TIP_SHA}."

if [[ -n "${CHANGED}" ]]; then
  echo "Latest desired-state guard: ${JOB_NAME} is outdated. ${DEPLOY_BRANCH} tip ${TIP_SHA} changed its desired state since ${CI_COMMIT_SHA}:" >&2
  sed -n '1,20s/^/  /p' <<< "${CHANGED}" >&2
  echo "Latest desired-state guard: SUPERSEDED - run ${JOB_NAME} from the newest ${DEPLOY_BRANCH} pipeline instead. Nothing was changed." >&2
  # Exit 3 is reserved for "superseded" (the only certain, harmless outcome);
  # automatic deploys allow it as a warning. Every uncertainty stays exit 1.
  exit "${SUPERSEDED_EXIT_CODE}"
fi
echo "Latest desired-state guard: ${JOB_NAME} desired state at ${CI_COMMIT_SHA} equals ${DEPLOY_BRANCH} tip ${TIP_SHA}."
