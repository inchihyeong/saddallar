# shellcheck shell=bash
# Shared "runtime reached the expected state" loop (source; do not execute).
#
# The caller must define VERIFY_SCRIPT (verify-cnpg-runtime.sh), REPORT_DIR and
# TMP_DIR. Used by deploy-cnpg.sh (expect Git target) and the ops tasks
# (switchover, resume: expect the live spec). Success needs
# CNPG_REQUIRED_CONSECUTIVE_PASSES read-only verifier passes in a row; any
# failure resets the streak. Nothing here mutates the cluster, and a failure
# is never downgraded: the caller stops without corrective action.

CNPG_REQUIRED_CONSECUTIVE_PASSES=3

replication_mode_of() {
  local line
  line="$(grep '^REPLICATION-MODE:' "$1" | tail -n 1 || true)"
  if [[ -n "${line}" ]]; then
    printf '%s' "${line#REPLICATION-MODE: }"
  else
    printf 'UNKNOWN'
  fi
}

summary_of() {
  local line
  line="$(grep '^SUMMARY:' "$1" | tail -n 1 || true)"
  [[ -n "${line}" ]] || line="SUMMARY: FAIL(verifier error: $(tail -n 1 "$1"))"
  printf '%s' "${line#SUMMARY: }"
}

# cnpg_wait_for_runtime <git|live> <budget-seconds> <interval-seconds> <label-prefix>
# Sets CNPG_WAIT_SUMMARY ("OK" or the last failing verdict) and
# CNPG_WAIT_REPLICATION_MODE. Returns 0 only after the required streak.
cnpg_wait_for_runtime() {
  local expect_from="$1" budget="$2" interval="$3" prefix="$4"
  local streak=0 round=0 deadline out="${TMP_DIR}/${4}-verify.out"
  deadline=$((SECONDS + budget))
  CNPG_WAIT_SUMMARY="FAIL(not run)"
  CNPG_WAIT_REPLICATION_MODE="NOT_RUN"
  while (( SECONDS < deadline )); do
    round=$((round + 1))
    if bash "${VERIFY_SCRIPT}" --expect-from="${expect_from}" --no-diagnostics \
        --report-dir="${REPORT_DIR}" --label="${prefix}-${round}" > "${out}" 2>&1; then
      streak=$((streak + 1))
      echo "verify round ${round}: PASS (${streak}/${CNPG_REQUIRED_CONSECUTIVE_PASSES})"
    else
      streak=0
      CNPG_WAIT_SUMMARY="$(summary_of "${out}")"
      echo "verify round ${round}: ${CNPG_WAIT_SUMMARY} (streak reset)"
    fi
    CNPG_WAIT_REPLICATION_MODE="$(replication_mode_of "${out}")"
    if (( streak >= CNPG_REQUIRED_CONSECUTIVE_PASSES )); then
      break
    fi
    sleep "${interval}"
  done
  [[ -f "${out}" ]] && cat "${out}"
  if (( streak >= CNPG_REQUIRED_CONSECUTIVE_PASSES )); then
    CNPG_WAIT_SUMMARY="OK"
    return 0
  fi
  return 1
}
