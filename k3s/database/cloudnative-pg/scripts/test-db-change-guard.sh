#!/usr/bin/env bash
set -euo pipefail

GUARD="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/db-change-guard.sh"
WORK="$(mktemp -d)"
trap 'rm -rf -- "${WORK}"' EXIT
failures=0

git -C "${WORK}" init -q
git -C "${WORK}" config user.email test@example.invalid
git -C "${WORK}" config user.name test
commit() {
  local file
  for file in "$@"; do
    mkdir -p "${WORK}/$(dirname "${file}")"
    date +%s%N >> "${WORK}/${file}"
  done
  git -C "${WORK}" add -A
  git -C "${WORK}" commit -q -m change
  git -C "${WORK}" rev-parse HEAD
}

expect_rc() {
  local name="$1" expected="$2" before="$3" after="$4" rc=0
  (cd "${WORK}" && CI_COMMIT_BEFORE_SHA="${before}" CI_COMMIT_SHA="${after}" bash "${GUARD}") >/dev/null 2>&1 || rc=$?
  if [[ "${rc}" -eq "${expected}" ]]; then
    echo "PASS ${name}"
  else
    echo "FAIL ${name}: rc=${rc}, expected ${expected}" >&2
    failures=$((failures + 1))
  fi
}

base="$(commit README.md)"
cnpg="$(commit k3s/database/cloudnative-pg/environments/dev/kustomization.yaml)"
expect_rc "CNPG only passes" 0 "${base}" "${cnpg}"
flyway="$(commit database/migrations/V99__x.sql)"
expect_rc "Flyway only passes" 0 "${cnpg}" "${flyway}"
expect_rc "CNPG + Flyway in one push fails" 1 "${base}" "${flyway}"
both="$(commit k3s/database/cloudnative-pg/overlays/ha-sync/patch-cluster.yaml database/migrations/V100__y.sql)"
expect_rc "one commit touching CNPG manifest and a migration fails" 1 "${flyway}" "${both}"
other="$(commit BE/src/Main.java database/scripts/run-k8s-migration.sh)"
expect_rc "migration runner alone passes" 0 "${both}" "${other}"

# Only paths that change DB state count; CI definitions, scripts, the Flyway
# image and Job manifest do not (the Phase 3 merge pipeline #221612 failed here).
phase3="$(commit .gitlab/cnpg.yml k3s/database/cloudnative-pg/scripts/db-change-guard.sh \
  k3s/database/cloudnative-pg/scripts/validate-cnpg.sh .gitlab/database.yml)"
expect_rc "(1) Phase 3 shape: cnpg.yml + CNPG scripts + database.yml passes" 0 "${other}" "${phase3}"
phase4="$(commit k3s/database/cloudnative-pg/scripts/pg-collector.sh .gitlab/database.yml \
  database/migrations/V202609251200__grant_monitor_read_flyway_history.sql)"
expect_rc "(2) Phase 4 shape: CNPG scripts + database.yml + new migration passes" 0 "${phase3}" "${phase4}"
topology="$(commit k3s/database/cloudnative-pg/environments/dev/kustomization.yaml database/migrations/V101__z.sql)"
expect_rc "(3) CNPG environments/dev + new migration fails" 1 "${phase4}" "${topology}"
scripts_only="$(commit k3s/database/cloudnative-pg/scripts/verify-cnpg-runtime.sh)"
expect_rc "(4) CNPG scripts only passes" 0 "${topology}" "${scripts_only}"
migration_only="$(commit database/migrations/V102__w.sql)"
expect_rc "(5) migration only passes" 0 "${scripts_only}" "${migration_only}"
flyway_machinery="$(commit k3s/database/cloudnative-pg/overlays/ha-sync/patch-cluster.yaml \
  database/Dockerfile k3s/database/flyway/flyway-job.yaml)"
expect_rc "CNPG manifest + Flyway image/Job manifest (no migration) passes" 0 "${migration_only}" "${flyway_machinery}"
expect_rc "zero before SHA fails closed" 1 "0000000000000000000000000000000000000000" "${flyway_machinery}"
expect_rc "empty before SHA fails closed" 1 "" "${flyway_machinery}"
expect_rc "unknown before SHA fails closed" 1 "1111111111111111111111111111111111111111" "${flyway_machinery}"

if [[ "${failures}" -ne 0 ]]; then
  echo "${failures} DB change guard test(s) failed." >&2
  exit 1
fi
echo "DB change guard tests passed."
