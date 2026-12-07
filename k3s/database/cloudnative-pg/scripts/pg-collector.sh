# shellcheck shell=bash
# Shared read-only PostgreSQL collector (source this file; do not execute).
#
# The caller must define:
#   kube()      kubectl wrapper bound to the verified runtime-dev context
#   fail()      prints a message and exits non-zero
#   NAMESPACE   target namespace (saddallar)
#   TMP_DIR     private temporary directory
# and must call pg_collector_cleanup from its EXIT trap.
#
# pg_collect runs one checked-in SELECT (a .sql file) as saddallar_monitor via
# the digest-pinned pg-collector-job.yaml against saddallar-db-rw and writes
# the single JSON line it prints to an output file. Any collection failure is
# written as {"collect_error": "..."} so the caller's verdict fails closed.
# Kubernetes access here is limited to: auth can-i, create -f of the rendered
# collector Job, get job, logs, delete job.

PG_COLLECTOR_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PG_COLLECTOR_TEMPLATE="${PG_COLLECTOR_DIR}/pg-collector-job.yaml"
PG_COLLECTOR_TIMEOUT_SECONDS=150
PG_COLLECTOR_JOB=""

pg_collector_cleanup() {
  if [[ -n "${PG_COLLECTOR_JOB}" ]]; then
    kube -n "${NAMESPACE}" delete job "${PG_COLLECTOR_JOB}" --ignore-not-found --wait=false >/dev/null 2>&1 || true
    PG_COLLECTOR_JOB=""
  fi
}

# RBAC the collector needs; refuse early instead of failing mid-run.
pg_collector_preflight() {
  local verb resource result
  for verb in create get delete; do
    result="$(kube auth can-i "${verb}" jobs.batch -n "${NAMESPACE}")"
    [[ "${result}" == "yes" ]] || fail "Collector RBAC lacks ${verb} permission for jobs.batch."
  done
  resource="pods"
  result="$(kube auth can-i get "${resource}" --subresource=log -n "${NAMESPACE}")"
  [[ "${result}" == "yes" ]] || fail "Collector RBAC lacks get permission for pods/log."
}

# pg_collect <name-prefix> <database> <sql-file> <output-json>
pg_collect() {
  local prefix="$1" database="$2" sql_file="$3" output="$4"
  local suffix status_line succeeded="" failed="" deadline manifest="${TMP_DIR}/${prefix}-job.yaml"
  [[ "${prefix}" =~ ^[a-z0-9-]{1,24}$ ]] || fail "invalid collector name prefix: ${prefix}"
  [[ "${database}" =~ ^[a-z_][a-z0-9_]*$ ]] || fail "invalid collector database: ${database}"
  [[ -r "${sql_file}" ]] || fail "collector SQL file is missing: ${sql_file}"

  suffix="$(printf '%s' "${CI_JOB_ID:-local}-${RANDOM}${RANDOM}" | tr -cd 'a-z0-9-' | cut -c1-30)"
  PG_COLLECTOR_JOB="${prefix}-${suffix}"
  python3 - "${PG_COLLECTOR_TEMPLATE}" "${PG_COLLECTOR_JOB}" "${database}" "${prefix}" "${sql_file}" \
    > "${manifest}" <<'PY'
import sys
from pathlib import Path

import yaml

template, name, database, appname, sql_file = sys.argv[1:]
job = yaml.safe_load(Path(template).read_text(encoding="utf-8"))
job["metadata"]["name"] = name
container = job["spec"]["template"]["spec"]["containers"][0]
values = {
    "PGDATABASE": database,
    "PGAPPNAME": appname,
    "COLLECT_SQL": Path(sql_file).read_text(encoding="utf-8"),
}
for entry in container["env"]:
    if entry["name"] in values:
        entry["value"] = values.pop(entry["name"])
if values:
    raise SystemExit(f"collector template is missing env entries: {sorted(values)}")
print(yaml.safe_dump(job, sort_keys=False))
PY
  if ! kube -n "${NAMESPACE}" create -f "${manifest}" >/dev/null; then
    PG_COLLECTOR_JOB=""
    printf '{"collect_error": "could not create collector Job"}\n' > "${output}"
    return 0
  fi

  deadline=$((SECONDS + PG_COLLECTOR_TIMEOUT_SECONDS))
  while (( SECONDS < deadline )); do
    status_line="$(kube -n "${NAMESPACE}" get job "${PG_COLLECTOR_JOB}" \
      -o jsonpath='{.status.succeeded} {.status.failed}' 2>/dev/null || true)"
    read -r succeeded failed <<< "${status_line}"
    [[ "${succeeded:-0}" -ge 1 || "${failed:-0}" -ge 1 ]] && break
    sleep 2
  done

  kube -n "${NAMESPACE}" logs "job/${PG_COLLECTOR_JOB}" -c collect > "${TMP_DIR}/${prefix}.log" 2>/dev/null || true
  pg_collector_cleanup

  python3 - "${TMP_DIR}/${prefix}.log" "${succeeded:-0}" > "${output}" <<'PY'
import json
import re
import sys

log_path, succeeded = sys.argv[1], sys.argv[2]
lines = open(log_path, encoding="utf-8", errors="replace").read().splitlines()
payload = None
if "PG_COLLECT_JSON_BEGIN" in lines and "PG_COLLECT_JSON_END" in lines:
    body = lines[lines.index("PG_COLLECT_JSON_BEGIN") + 1:lines.index("PG_COLLECT_JSON_END")]
    if len(body) == 1:
        try:
            payload = json.loads(body[0])
        except ValueError:
            payload = None
if payload is None or succeeded in ("", "0"):
    # Error text only; never echo lines that could carry credentials.
    tail = [line for line in lines if not re.search(r"(?i)pass|secret|token", line)][-3:]
    payload = {"collect_error": "collector Job did not return data: " + " | ".join(tail)}
print(json.dumps(payload))
PY
}
