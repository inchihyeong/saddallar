#!/usr/bin/env bash
# Offline tests for require-latest-desired-state.sh with a local bare origin.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GUARD="${SCRIPT_DIR}/require-latest-desired-state.sh"
WORK="$(mktemp -d)"
trap 'rm -rf -- "${WORK}"' EXIT
failures=0

git init -q --bare "${WORK}/origin.git"
git clone -q "${WORK}/origin.git" "${WORK}/repo" 2>/dev/null
cd "${WORK}/repo"
git config user.email test@example.invalid
git config user.name test
git checkout -q -b Dev

commit() {
  local file
  for file in "$@"; do
    mkdir -p "$(dirname "${file}")"
    date +%s%N >> "${file}"
  done
  git add -A
  git commit -q -m change
  git rev-parse HEAD
}
publish() { git push -q origin HEAD:refs/heads/Dev; }

expect() {
  local name="$1" expected="$2" job="$3" sha="$4" rc=0
  CI_PROJECT_DIR="${WORK}/repo" CI_COMMIT_SHA="${sha}" bash "${GUARD}" "${job}" > "${WORK}/out" 2>&1 || rc=$?
  if [[ "${rc}" -eq "${expected}" ]]; then
    echo "PASS ${name}"
  else
    echo "FAIL ${name}: rc=${rc}, expected ${expected}" >&2
    sed 's/^/    /' "${WORK}/out" >&2
    failures=$((failures + 1))
  fi
}

base="$(commit BE/src/App.java k3s/infra/kafka/workload/a.yaml AI/agent-server/app/main.py)"
publish
expect "at the tip of Dev" 0 backend-deploy "${base}"

docs="$(commit README.md docs/x.md)"; publish
expect "newer unrelated commit does not block" 0 backend-deploy "${base}"

be="$(commit BE/src/deep/nested/Service.java)"; publish
expect "newer image source change blocks backend-deploy" 3 backend-deploy "${base}"
grep -q "BE/src/deep/nested/Service.java" "${WORK}/out" || { echo "FAIL changed path is reported" >&2; failures=$((failures + 1)); }
# Superseded (exit 3, allowed as a warning on automatic deploys) is only ever
# reported with this marker; uncertain outcomes below keep exit 1.
grep -q "SUPERSEDED - run backend-deploy from the newest Dev pipeline" "${WORK}/out" || { echo "FAIL superseded marker" >&2; failures=$((failures + 1)); }
expect "same change does not block kafka-deploy" 0 kafka-deploy "${base}"
expect "config-only ignores image sources" 0 backend-config-deploy "${base}"

contracts="$(commit AI/contracts/schema.json)"; publish
expect "shared AI contract change blocks agent-deploy" 3 agent-deploy "${be}"
expect "shared AI contract change blocks mcp-deploy" 3 mcp-deploy "${be}"

kafka="$(commit k3s/infra/kafka/workload/b.yaml)"; publish
expect "kafka manifest change blocks an older kafka-deploy (ec4dc886 case)" 3 kafka-deploy "${contracts}"
expect "latest pipeline passes" 0 kafka-deploy "${kafka}"

ci="$(commit .gitlab-ci.yml .gitlab/common.yml)"; publish
expect "shared CI files do not block (ci-shared is not desired state)" 0 cnpg-deploy "${kafka}"
cnpg_ci="$(commit .gitlab/cnpg.yml)"; publish
expect "the job's own CI definition (ci-own) blocks" 3 cnpg-deploy "${ci}"
readme="$(commit k3s/database/cloudnative-pg/README.md)"; publish
expect "component README does not block" 0 cnpg-deploy "${cnpg_ci}"

expect "unknown job fails closed" 1 no-such-job "${readme}"
expect "missing job name fails closed" 1 "" "${readme}"
expect "unknown commit fails closed" 1 backend-deploy "1111111111111111111111111111111111111111"

git remote set-url origin "${WORK}/missing.git"
expect "origin/Dev fetch failure fails closed" 1 backend-deploy "${readme}"

if [[ "${failures}" -ne 0 ]]; then
  echo "${failures} latest desired-state guard test(s) failed." >&2
  exit 1
fi
echo "Latest desired-state guard tests passed."
