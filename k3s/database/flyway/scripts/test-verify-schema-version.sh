#!/usr/bin/env bash
# Offline behaviour tests for verify-schema-version.sh (fake kubectl, no cluster).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../../.." && pwd)"
CHECK="${SCRIPT_DIR}/verify-schema-version.sh"
WORK="$(mktemp -d)"
trap 'rm -rf -- "${WORK}"' EXIT
CONTEXT="s15-fintech-finance-sub1/S15P21D103:runtime-dev"
failures=0

mkdir -p "${WORK}/bin"
cat > "${WORK}/bin/kubectl" <<'EOF'
#!/usr/bin/env bash
echo "kubectl $*" >> "${FAKE_DIR}/calls.log"
args=" $* "
if [[ "$1 $2" == "config current-context" ]]; then echo "${FAKE_CONTEXT}"; exit 0; fi
case "${args}" in
  *" auth can-i "*) echo yes ;;
  *" get cluster saddallar-db "*) cat "${FAKE_DIR}/cluster.json" ;;
  *" create -f "*)
    manifest="${@: -1}"
    cp "${manifest}" "${FAKE_DIR}/manifest.yaml"
    grep -q 'image: ghcr.io/cloudnative-pg/postgresql@sha256:' "${manifest}" || exit 1
    echo created ;;
  *" get job "*) cat "${FAKE_DIR}/job-status" ;;
  *" logs job/"*) cat "${FAKE_DIR}/logs" ;;
  *" delete job "*) echo deleted ;;
  *) echo "fake kubectl: unexpected call: $*" >&2; exit 97 ;;
esac
EOF
chmod +x "${WORK}/bin/kubectl"

# History rows for every repository migration, in version order.
history_json() {
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="${SCRIPT_DIR}" python3 - "${REPO_ROOT}/database/migrations" "$@" <<'PY'
import json, sys
from flyway_schema_check import display, repo_migrations
repo = repo_migrations(sys.argv[1])
mode = sys.argv[2]
rows = [{"installed_rank": i, "version": display(k), "type": "SQL", "script": repo[k], "success": True}
        for i, k in enumerate(sorted(repo), start=1)]
if mode == "missing":
    rows = rows[:-1]
if mode == "ahead":
    rows.append({"installed_rank": 999, "version": "209912312359", "type": "SQL",
                 "script": "V209912312359__future.sql", "success": True})
print(json.dumps({"in_recovery": False, "rows": rows}))
PY
}

run_case() {
  local name="$1" mode="$2" context="${3:-${CONTEXT}}" case_dir
  case_dir="${WORK}/${name}"
  mkdir -p "${case_dir}"
  : > "${case_dir}/calls.log"
  if [[ "${mode}" == "hibernated" ]]; then
    echo '{"kind":"Cluster","metadata":{"annotations":{"cnpg.io/hibernation":"on"}},"status":{}}' > "${case_dir}/cluster.json"
  else
    echo '{"kind":"Cluster","metadata":{"annotations":{}},"status":{"conditions":[]}}' > "${case_dir}/cluster.json"
  fi
  if [[ "${mode}" == "denied" ]]; then
    printf '0 1' > "${case_dir}/job-status"
    printf 'PG_COLLECT_JSON_BEGIN\nERROR:  permission denied for table flyway_schema_history\n' > "${case_dir}/logs"
  else
    printf '1 ' > "${case_dir}/job-status"
    { echo PG_COLLECT_JSON_BEGIN; history_json "${mode}"; echo PG_COLLECT_JSON_END; } > "${case_dir}/logs"
  fi
  rc=0
  env PATH="${WORK}/bin:${PATH}" FAKE_DIR="${case_dir}" FAKE_CONTEXT="${context}" KUBE_CONTEXT="${CONTEXT}" \
    CI_PROJECT_DIR="${case_dir}" CI_JOB_ID=77 \
    bash "${CHECK}" --label=test > "${case_dir}/out.log" 2>&1 || rc=$?
  LAST="${case_dir}"
}

expect() {
  if eval "$2"; then echo "PASS $1"; else echo "FAIL $1: $2" >&2; sed 's/^/    /' "${LAST}/out.log" >&2; failures=$((failures + 1)); fi
}

run_case equal equal
expect "live history equal to repository passes" '[[ ${rc} -eq 0 ]] && grep -q "^SUMMARY: PASS" "${LAST}/out.log"'
expect "reads the saddallar database with the history SQL" 'grep -q "value: saddallar$" "${LAST}/manifest.yaml" && grep -q "FROM flyway_schema_history" "${LAST}/manifest.yaml"'
expect "collector Job is deleted" 'grep -q "delete job flyway-schema-77" "${LAST}/calls.log"'
expect "never mutates" '! grep -Eq " (apply|patch|exec|edit|annotate|label|scale|rollout) " "${LAST}/calls.log"'
expect "writes a JSON report" '[[ -s "${LAST}/cnpg-verify-report/test-schema-report.json" ]]'

run_case missing missing
expect "missing migration fails" '[[ ${rc} -ne 0 ]] && grep -q "^SUMMARY: FAIL(missing)" "${LAST}/out.log"'
expect "missing lists the version and the retry instruction" 'grep -q "202609251200 (V202609251200__grant_monitor_read_flyway_history.sql)" "${LAST}/out.log" && grep -q "Run database-migrate in the pipeline that contains these migrations first, then retry this job." "${LAST}/out.log"'

run_case ahead ahead
expect "database ahead fails with its own message" '[[ ${rc} -ne 0 ]] && grep -q "^SUMMARY: FAIL(ahead)" "${LAST}/out.log" && grep -q "AHEAD of the repository" "${LAST}/out.log"'

run_case denied denied
expect "unreadable history fails and names the grant migration" '[[ ${rc} -ne 0 ]] && grep -q "FAIL\[unreadable\]" "${LAST}/out.log" && grep -q "V202609251200__grant_monitor_read_flyway_history.sql" "${LAST}/out.log"'

run_case hibernated hibernated
expect "hibernated cluster fails closed before any Job" '[[ ${rc} -ne 0 ]] && grep -q "is hibernated" "${LAST}/out.log" && grep -q "OPS_TASK=cnpg-resume" "${LAST}/out.log" && ! grep -q " create " "${LAST}/calls.log"'

run_case wrong-context equal "other-context"
expect "mismatched kubectl context is refused before any Job" '[[ ${rc} -ne 0 ]] && ! grep -q " create " "${LAST}/calls.log"'

if [[ "${failures}" -ne 0 ]]; then
  echo "${failures} schema version check test(s) failed." >&2
  exit 1
fi
echo "Schema version check behaviour tests passed."
