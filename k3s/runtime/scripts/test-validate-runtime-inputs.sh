#!/usr/bin/env bash

# Offline tests for pure runtime validation. All input values are dummy fixtures
# and no ignored local Secret file is read.
set +xv
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VALIDATOR="${SCRIPT_DIR}/validate-runtime-inputs.sh"
FIXTURE_DIR=""
BACKEND_MARKER="G3_BACKEND_SECRET_DO_NOT_PRINT_9384"
REDIS_MARKER="G3_REDIS_SECRET_DO_NOT_PRINT_5721"

fail() {
  echo "$1" >&2
  exit 1
}

cleanup() {
  [[ -n "${FIXTURE_DIR}" ]] || return
  rm -f -- \
    "${FIXTURE_DIR}/valid.config.env" \
    "${FIXTURE_DIR}/invalid.config.env" \
    "${FIXTURE_DIR}/empty.env" \
    "${FIXTURE_DIR}/valid.backend.secret.env" \
    "${FIXTURE_DIR}/invalid.backend.secret.env" \
    "${FIXTURE_DIR}/empty.backend.secret.env" \
    "${FIXTURE_DIR}/valid.redis.secret.env" \
    "${FIXTURE_DIR}/invalid.redis.secret.env" \
    "${FIXTURE_DIR}/empty.redis.secret.env" \
    "${FIXTURE_DIR}/valid.log" \
    "${FIXTURE_DIR}/missing-backend.log" \
    "${FIXTURE_DIR}/missing-redis.log" \
    "${FIXTURE_DIR}/missing-config.log" \
    "${FIXTURE_DIR}/empty-config.log" \
    "${FIXTURE_DIR}/empty-backend.log" \
    "${FIXTURE_DIR}/empty-redis.log" \
    "${FIXTURE_DIR}/invalid-config.log" \
    "${FIXTURE_DIR}/invalid-backend.log" \
    "${FIXTURE_DIR}/invalid-redis.log"
  rmdir "${FIXTURE_DIR}" 2>/dev/null || true
}

command -v python3 >/dev/null 2>&1 || fail "python3 is required for this offline test."
command -v rg >/dev/null 2>&1 || fail "rg is required for this offline test."
command -v sha256sum >/dev/null 2>&1 || fail "sha256sum is required for this offline test."

FIXTURE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/runtime-validation-test.XXXXXX")"
trap cleanup EXIT

printf '%s\n' \
  'SPRING_PROFILES_ACTIVE=prod' \
  'SECURE=true' \
  'SPRING_DATASOURCE_URL=jdbc:postgresql://dummy-db:5432/dummy' \
  'KAFKA_BOOTSTRAP_SERVERS=dummy-kafka:9092' \
  'SPRING_DATA_REDIS_HOST=dummy-redis' \
  'SPRING_DATA_REDIS_PORT=6379' \
  'SPRING_DATA_REDIS_USERNAME=default' \
  'APP_CORS_ALLOWED_ORIGINS=https://example.invalid' \
  'GOOGLE_CLIENT_ID=dummy-client-id' \
  'GOOGLE_REDIRECT_URI=https://example.invalid/auth/google/callback' \
  'KIS_URL=https://example.invalid' \
  'APPKEY_ENC_CURRENT_KEY_ID=v1' \
  'AI_OUTBOX_RELAY_ENABLED=true' \
  'AI_CHAT_EVENTS_CONSUMER_ENABLED=true' \
  'AI_NOTIFICATIONS_ENABLED=true' \
  'AI_JOB_WATCHDOG_ENABLED=true' \
  > "${FIXTURE_DIR}/valid.config.env"
cp -- "${FIXTURE_DIR}/valid.config.env" "${FIXTURE_DIR}/invalid.config.env"
sed -i 's/^SECURE=true$/SECURE=not-a-boolean/' "${FIXTURE_DIR}/invalid.config.env"
: > "${FIXTURE_DIR}/empty.env"

printf '%s\n' \
  "JWT_SECRET=${BACKEND_MARKER}_1234567890" \
  'GOOGLE_CLIENT_SECRET=DUMMY_ONLY' \
  'APPKEY_ENC_KEY_V1=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=' \
  > "${FIXTURE_DIR}/valid.backend.secret.env"
cp -- "${FIXTURE_DIR}/valid.backend.secret.env" "${FIXTURE_DIR}/invalid.backend.secret.env"
sed -i 's/^JWT_SECRET=.*/JWT_SECRET=short/' "${FIXTURE_DIR}/invalid.backend.secret.env"
: > "${FIXTURE_DIR}/empty.backend.secret.env"

printf '%s\n' "password=${REDIS_MARKER}_1234567890" \
  > "${FIXTURE_DIR}/valid.redis.secret.env"
printf '%s\n' 'password=short' > "${FIXTURE_DIR}/invalid.redis.secret.env"
: > "${FIXTURE_DIR}/empty.redis.secret.env"

config_hash_before="$(sha256sum "${FIXTURE_DIR}/valid.config.env" | awk '{print $1}')"
backend_hash_before="$(sha256sum "${FIXTURE_DIR}/valid.backend.secret.env" | awk '{print $1}')"
redis_hash_before="$(sha256sum "${FIXTURE_DIR}/valid.redis.secret.env" | awk '{print $1}')"

run_validate() {
  local config_file="$1"
  local backend_secret_file="$2"
  local redis_secret_file="$3"
  local log_file="$4"

  BACKEND_CONFIG_ENV_FILE="${config_file}" \
  BACKEND_PROD_SECRET_ENV="${backend_secret_file}" \
  REDIS_PROD_SECRET_ENV="${redis_secret_file}" \
    "${VALIDATOR}" > "${log_file}" 2>&1
}

assert_no_secret_marker() {
  local log_file="$1"
  if rg -F -q "${BACKEND_MARKER}" "${log_file}" || \
     rg -F -q "${REDIS_MARKER}" "${log_file}"; then
    fail "Validation output leaked a dummy secret marker."
  fi
}

expect_failure() {
  local log_file="$1"
  shift
  if "$@" > "${log_file}" 2>&1; then
    fail "Expected validation to fail."
  fi
  assert_no_secret_marker "${log_file}"
}

# A/M: valid dummy contract and explicit config override.
run_validate \
  "${FIXTURE_DIR}/valid.config.env" \
  "${FIXTURE_DIR}/valid.backend.secret.env" \
  "${FIXTURE_DIR}/valid.redis.secret.env" \
  "${FIXTURE_DIR}/valid.log"
assert_no_secret_marker "${FIXTURE_DIR}/valid.log"

# B/C/D/E/F/G: source-level fail-fast behavior.
expect_failure "${FIXTURE_DIR}/missing-backend.log" \
  env -u BACKEND_PROD_SECRET_ENV \
      BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/valid.config.env" \
      REDIS_PROD_SECRET_ENV="${FIXTURE_DIR}/valid.redis.secret.env" \
      "${VALIDATOR}"
expect_failure "${FIXTURE_DIR}/missing-redis.log" \
  env -u REDIS_PROD_SECRET_ENV \
      BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/valid.config.env" \
      BACKEND_PROD_SECRET_ENV="${FIXTURE_DIR}/valid.backend.secret.env" \
      "${VALIDATOR}"
expect_failure "${FIXTURE_DIR}/missing-config.log" \
  env BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/does-not-exist.env" \
      BACKEND_PROD_SECRET_ENV="${FIXTURE_DIR}/valid.backend.secret.env" \
      REDIS_PROD_SECRET_ENV="${FIXTURE_DIR}/valid.redis.secret.env" \
      "${VALIDATOR}"
expect_failure "${FIXTURE_DIR}/empty-config.log" \
  env BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/empty.env" \
      BACKEND_PROD_SECRET_ENV="${FIXTURE_DIR}/valid.backend.secret.env" \
      REDIS_PROD_SECRET_ENV="${FIXTURE_DIR}/valid.redis.secret.env" \
      "${VALIDATOR}"
expect_failure "${FIXTURE_DIR}/empty-backend.log" \
  env BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/valid.config.env" \
      BACKEND_PROD_SECRET_ENV="${FIXTURE_DIR}/empty.backend.secret.env" \
      REDIS_PROD_SECRET_ENV="${FIXTURE_DIR}/valid.redis.secret.env" \
      "${VALIDATOR}"
expect_failure "${FIXTURE_DIR}/empty-redis.log" \
  env BACKEND_CONFIG_ENV_FILE="${FIXTURE_DIR}/valid.config.env" \
      BACKEND_PROD_SECRET_ENV="${FIXTURE_DIR}/valid.backend.secret.env" \
      REDIS_PROD_SECRET_ENV="${FIXTURE_DIR}/empty.redis.secret.env" \
      "${VALIDATOR}"

# H/I/J: existing backend and Redis validator rules remain authoritative.
expect_failure "${FIXTURE_DIR}/invalid-config.log" \
  run_validate \
    "${FIXTURE_DIR}/invalid.config.env" \
    "${FIXTURE_DIR}/valid.backend.secret.env" \
    "${FIXTURE_DIR}/valid.redis.secret.env" \
    "${FIXTURE_DIR}/invalid-config.log"
expect_failure "${FIXTURE_DIR}/invalid-backend.log" \
  run_validate \
    "${FIXTURE_DIR}/valid.config.env" \
    "${FIXTURE_DIR}/invalid.backend.secret.env" \
    "${FIXTURE_DIR}/valid.redis.secret.env" \
    "${FIXTURE_DIR}/invalid-backend.log"
expect_failure "${FIXTURE_DIR}/invalid-redis.log" \
  run_validate \
    "${FIXTURE_DIR}/valid.config.env" \
    "${FIXTURE_DIR}/valid.backend.secret.env" \
    "${FIXTURE_DIR}/invalid.redis.secret.env" \
    "${FIXTURE_DIR}/invalid-redis.log"

# L: pure validation never mutates any source input.
[[ "${config_hash_before}" == "$(sha256sum "${FIXTURE_DIR}/valid.config.env" | awk '{print $1}')" ]] || \
  fail "Backend config source was mutated."
[[ "${backend_hash_before}" == "$(sha256sum "${FIXTURE_DIR}/valid.backend.secret.env" | awk '{print $1}')" ]] || \
  fail "Backend secret source was mutated."
[[ "${redis_hash_before}" == "$(sha256sum "${FIXTURE_DIR}/valid.redis.secret.env" | awk '{print $1}')" ]] || \
  fail "Redis secret source was mutated."

echo "Runtime input validation: PASS"
