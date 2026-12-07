#!/usr/bin/env bash

# Offline tests for generator-input materialization. All inputs are clearly
# marked dummy values and no repository secret file is read.
set +xv
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
MATERIALIZE="${SCRIPT_DIR}/materialize-runtime-inputs.sh"
CLEANUP="${SCRIPT_DIR}/cleanup-runtime-inputs.sh"
LOW_GENERATED="${REPO_ROOT}/k3s/runtime/overlays/low-cost/.generated"
HA_GENERATED="${REPO_ROOT}/k3s/runtime/overlays/ha/.generated"
FIXTURE_DIR=""
OWNERSHIP_SENTINEL="${LOW_GENERATED}/.g2.1-test-ownership-sentinel"
BACKEND_MARKER="G2_BACKEND_SECRET_DO_NOT_PRINT_9384"
REDIS_MARKER="G2_REDIS_SECRET_DO_NOT_PRINT_5721"

fail() {
  echo "$1" >&2
  exit 1
}

cleanup_all() {
  # The trap is registered only after both generated directories were proven
  # absent, so this exact sentinel can only be test-owned.
  rm -f -- "${OWNERSHIP_SENTINEL}"
  if [[ -L "${LOW_GENERATED}" ]]; then
    rm -- "${LOW_GENERATED}"
  fi
  "${CLEANUP}" low-cost >/dev/null 2>&1 || true
  "${CLEANUP}" ha >/dev/null 2>&1 || true
  [[ -n "${FIXTURE_DIR}" ]] || return
  rm -f -- \
    "${FIXTURE_DIR}/backend.config.env" \
    "${FIXTURE_DIR}/backend.secret.env" \
    "${FIXTURE_DIR}/redis.secret.env" \
    "${FIXTURE_DIR}/empty.env" \
    "${FIXTURE_DIR}/materialize.log" \
    "${FIXTURE_DIR}/rendered.yaml" \
    "${FIXTURE_DIR}/preexisting-generated.log" \
    "${FIXTURE_DIR}/overwrite.log" \
    "${FIXTURE_DIR}/cleanup.log" \
    "${FIXTURE_DIR}/cleanup-idempotent.log" \
    "${FIXTURE_DIR}/invalid-profile.log" \
    "${FIXTURE_DIR}/missing-backend.log" \
    "${FIXTURE_DIR}/missing-redis.log" \
    "${FIXTURE_DIR}/missing-file.log" \
    "${FIXTURE_DIR}/empty-file.log" \
    "${FIXTURE_DIR}/symlink-destination.log" \
    "${FIXTURE_DIR}/symlink-cleanup.log"
  rmdir "${FIXTURE_DIR}" 2>/dev/null || true
}

# Preconditions must run before an EXIT trap exists. A pre-existing generated
# directory belongs to an operator or CI job, never to this test.
for command in kubectl python3 rg sha256sum stat git; do
  command -v "${command}" >/dev/null 2>&1 || fail "${command} is required for this offline test."
done
python3 -c 'import yaml' >/dev/null 2>&1 || \
  fail "PyYAML is required for rendered YAML assertions."
[[ ! -e "${LOW_GENERATED}" ]] || fail "low-cost .generated must be absent before this test."
[[ ! -e "${HA_GENERATED}" ]] || fail "ha .generated must be absent before this test."

# Every cleanup action below is now limited to test-owned fixtures.
FIXTURE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/runtime-materialize-test.XXXXXX")"
trap cleanup_all EXIT

# G-2.1 regression: this child must fail at its pre-existing ownership check
# before registering its own cleanup trap. The parent owns and later removes
# this sentinel only after proving it was preserved byte-for-byte.
mkdir -m 700 "${LOW_GENERATED}"
printf '%s\n' 'G2_1_TEST_OWNERSHIP_SENTINEL' > "${OWNERSHIP_SENTINEL}"
chmod 600 "${OWNERSHIP_SENTINEL}"
sentinel_hash_before="$(sha256sum "${OWNERSHIP_SENTINEL}" | awk '{print $1}')"
if "${SCRIPT_DIR}/test-materialize-runtime-inputs.sh" > "${FIXTURE_DIR}/preexisting-generated.log" 2>&1; then
  fail "Pre-existing generated ownership regression unexpectedly succeeded."
fi
[[ -d "${LOW_GENERATED}" ]] || fail "Child test removed the pre-existing generated directory."
[[ -f "${OWNERSHIP_SENTINEL}" ]] || fail "Child test removed the pre-existing sentinel."
[[ "${sentinel_hash_before}" == "$(sha256sum "${OWNERSHIP_SENTINEL}" | awk '{print $1}')" ]] || \
  fail "Child test modified the pre-existing sentinel."
rm -f -- "${OWNERSHIP_SENTINEL}"
rmdir "${LOW_GENERATED}"

printf '%s\n' \
  'SPRING_PROFILES_ACTIVE=prod' \
  'TEST_RUNTIME_CONFIG=dummy' \
  > "${FIXTURE_DIR}/backend.config.env"
printf '%s\n' \
  "JWT_SECRET=${BACKEND_MARKER}" \
  'GOOGLE_CLIENT_SECRET=DUMMY_ONLY' \
  'APPKEY_ENC_KEY_V1=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=' \
  > "${FIXTURE_DIR}/backend.secret.env"
printf '%s\n' "password=${REDIS_MARKER}" \
  > "${FIXTURE_DIR}/redis.secret.env"
: > "${FIXTURE_DIR}/empty.env"

config_hash_before="$(sha256sum "${FIXTURE_DIR}/backend.config.env" | awk '{print $1}')"
backend_hash_before="$(sha256sum "${FIXTURE_DIR}/backend.secret.env" | awk '{print $1}')"
redis_hash_before="$(sha256sum "${FIXTURE_DIR}/redis.secret.env" | awk '{print $1}')"

run_materialize() {
  local profile="$1"
  BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/backend.config.env" \
  BACKEND_PROD_SECRET_ENV="${FIXTURE_DIR}/backend.secret.env" \
  REDIS_PROD_SECRET_ENV="${FIXTURE_DIR}/redis.secret.env" \
    "${MATERIALIZE}" "${profile}" > "${FIXTURE_DIR}/materialize.log" 2>&1
}

assert_no_secret_log_leak() {
  if rg -F -q "${BACKEND_MARKER}" "${FIXTURE_DIR}/materialize.log" || \
     rg -F -q "${REDIS_MARKER}" "${FIXTURE_DIR}/materialize.log"; then
    fail "Materialization output leaked a dummy secret marker."
  fi
}

assert_generated_files() {
  local generated_dir="$1"
  cmp -s "${FIXTURE_DIR}/backend.config.env" "${generated_dir}/backend.config.env" || \
    fail "Backend config bytes were not preserved."
  cmp -s "${FIXTURE_DIR}/backend.secret.env" "${generated_dir}/backend.secret.env" || \
    fail "Backend secret bytes were not preserved."
  cmp -s "${FIXTURE_DIR}/redis.secret.env" "${generated_dir}/redis.secret.env" || \
    fail "Redis secret bytes were not preserved."
  [[ "$(stat -c '%a' "${generated_dir}")" == "700" ]] || fail "Generated directory mode is not 700."
  for file in backend.config.env backend.secret.env redis.secret.env; do
    [[ "$(stat -c '%a' "${generated_dir}/${file}")" == "600" ]] || \
      fail "Generated file mode is not 600."
  done
}

expect_failure() {
  local log_file="$1"
  shift
  if "$@" > "${log_file}" 2>&1; then
    fail "Expected command to fail."
  fi
  if rg -F -q "${BACKEND_MARKER}" "${log_file}" || \
     rg -F -q "${REDIS_MARKER}" "${log_file}"; then
    fail "Failure output leaked a dummy secret marker."
  fi
}

# A: low-cost success, exact byte preservation, permissions, source immutability
run_materialize low-cost
assert_no_secret_log_leak
assert_generated_files "${LOW_GENERATED}"
[[ ! -e "${HA_GENERATED}" ]] || fail "low-cost materialization created HA inputs."
config_hash_after="$(sha256sum "${FIXTURE_DIR}/backend.config.env" | awk '{print $1}')"
backend_hash_after="$(sha256sum "${FIXTURE_DIR}/backend.secret.env" | awk '{print $1}')"
redis_hash_after="$(sha256sum "${FIXTURE_DIR}/redis.secret.env" | awk '{print $1}')"
[[ "${config_hash_before}" == "${config_hash_after}" ]] || fail "Backend config source was mutated."
[[ "${backend_hash_before}" == "${backend_hash_after}" ]] || fail "Backend secret source was mutated."
[[ "${redis_hash_before}" == "${redis_hash_after}" ]] || fail "Redis secret source was mutated."

# Generated inputs must remain ignored while materialized.
if git -C "${REPO_ROOT}" status --short --untracked-files=all | \
  rg -F -q 'k3s/runtime/overlays/low-cost/.generated'; then
  fail "Generated runtime input appeared as a Git candidate."
fi

# Kustomize integration smoke with materialized dummy inputs.
kubectl kustomize "${REPO_ROOT}/k3s/runtime/overlays/low-cost" > "${FIXTURE_DIR}/rendered.yaml"
python3 - "${FIXTURE_DIR}/rendered.yaml" <<'PY'
import sys
from pathlib import Path

import yaml

documents = [item for item in yaml.safe_load_all(Path(sys.argv[1]).read_text()) if item]


def generated(kind, name):
    prefix = name + "-"
    matches = [
        item for item in documents
        if item.get("kind") == kind and item.get("metadata", {}).get("name", "").startswith(prefix)
    ]
    assert len(matches) == 1
    return matches[0]["metadata"]["name"]


backend = next(item for item in documents if item.get("kind") == "Deployment" and item["metadata"]["name"] == "backend")
redis = next(item for item in documents if item.get("kind") == "Deployment" and item["metadata"]["name"] == "redis")
config = generated("ConfigMap", "saddallar-backend-config")
backend_secret = generated("Secret", "saddallar-backend-secret")
redis_secret = generated("Secret", "saddallar-redis-secret")
backend_container = backend["spec"]["template"]["spec"]["containers"][0]
redis_container = redis["spec"]["template"]["spec"]["containers"][0]
assert backend_container["envFrom"][0]["configMapRef"]["name"] == config
assert backend_container["envFrom"][1]["secretRef"]["name"] == backend_secret
backend_redis_ref = next(item for item in backend_container["env"] if item["name"] == "SPRING_DATA_REDIS_PASSWORD")
redis_password_ref = next(item for item in redis_container["env"] if item["name"] == "REDIS_PASSWORD")
assert backend_redis_ref["valueFrom"]["secretKeyRef"]["name"] == redis_secret
assert redis_password_ref["valueFrom"]["secretKeyRef"]["name"] == redis_secret
PY

# J: existing final input blocks overwrite and keeps the first materialization.
existing_hash="$(sha256sum "${LOW_GENERATED}/backend.secret.env" | awk '{print $1}')"
expect_failure "${FIXTURE_DIR}/overwrite.log" run_materialize low-cost
[[ "${existing_hash}" == "$(sha256sum "${LOW_GENERATED}/backend.secret.env" | awk '{print $1}')" ]] || \
  fail "Existing generated input was overwritten."

# K/L: exact cleanup and idempotency.
"${CLEANUP}" low-cost > "${FIXTURE_DIR}/cleanup.log" 2>&1
[[ ! -e "${LOW_GENERATED}" ]] || fail "Cleanup left low-cost generated inputs."
"${CLEANUP}" low-cost > "${FIXTURE_DIR}/cleanup-idempotent.log" 2>&1

# B: HA materialization remains isolated from low-cost.
run_materialize ha
assert_no_secret_log_leak
assert_generated_files "${HA_GENERATED}"
[[ ! -e "${LOW_GENERATED}" ]] || fail "HA materialization created low-cost inputs."
"${CLEANUP}" ha >/dev/null

# E: invalid profile
expect_failure "${FIXTURE_DIR}/invalid-profile.log" \
  env BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/backend.config.env" \
      BACKEND_PROD_SECRET_ENV="${FIXTURE_DIR}/backend.secret.env" \
      REDIS_PROD_SECRET_ENV="${FIXTURE_DIR}/redis.secret.env" \
      "${MATERIALIZE}" production

# F/G/H/I: fail-fast sources; no generated directory may remain.
expect_failure "${FIXTURE_DIR}/missing-backend.log" \
  env -u BACKEND_PROD_SECRET_ENV \
      BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/backend.config.env" \
      REDIS_PROD_SECRET_ENV="${FIXTURE_DIR}/redis.secret.env" \
      "${MATERIALIZE}" low-cost
expect_failure "${FIXTURE_DIR}/missing-redis.log" \
  env -u REDIS_PROD_SECRET_ENV \
      BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/backend.config.env" \
      BACKEND_PROD_SECRET_ENV="${FIXTURE_DIR}/backend.secret.env" \
      "${MATERIALIZE}" low-cost
expect_failure "${FIXTURE_DIR}/missing-file.log" \
  env BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/backend.config.env" \
      BACKEND_PROD_SECRET_ENV="${FIXTURE_DIR}/does-not-exist.env" \
      REDIS_PROD_SECRET_ENV="${FIXTURE_DIR}/redis.secret.env" \
      "${MATERIALIZE}" low-cost
expect_failure "${FIXTURE_DIR}/empty-file.log" \
  env BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/empty.env" \
      BACKEND_PROD_SECRET_ENV="${FIXTURE_DIR}/backend.secret.env" \
      REDIS_PROD_SECRET_ENV="${FIXTURE_DIR}/redis.secret.env" \
      "${MATERIALIZE}" low-cost
[[ ! -e "${LOW_GENERATED}" ]] || fail "Failed materialization left low-cost inputs."

# Destination symlinks are never followed or removed by either helper.
ln -s "${FIXTURE_DIR}" "${LOW_GENERATED}"
expect_failure "${FIXTURE_DIR}/symlink-destination.log" run_materialize low-cost
expect_failure "${FIXTURE_DIR}/symlink-cleanup.log" "${CLEANUP}" low-cost
rm -- "${LOW_GENERATED}"

echo "Runtime input materialization: PASS"
