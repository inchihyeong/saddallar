#!/usr/bin/env bash
# Offline behaviour tests for the mutating CNPG ops tasks
# (ops-cnpg-switchover.sh, ops-cnpg-hibernation.sh) with a fake kubectl, a
# fake kubectl-cnpg plugin and a scripted fake verifier. Never contacts a
# cluster. Focus: every refusal happens before the single mutating call, the
# mutating call is issued exactly once, and a failed post-check is reported,
# never reverted.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../../.." && pwd)"
WORK="$(mktemp -d)"
trap '[[ -n "${KEEP_WORK:-}" ]] || rm -rf -- "${WORK}"' EXIT
CONTEXT="s15-fintech-finance-sub1/S15P21D103:runtime-dev"
failures=0

mkdir -p "${WORK}/bin"
cat > "${WORK}/bin/kubectl" <<'EOF'
#!/usr/bin/env bash
echo "kubectl $*" >> "${FAKE_DIR}/calls.log"
args=" $* "
if [[ "$1 $2" == "config current-context" ]]; then echo "${FAKE_CONTEXT}"; exit 0; fi
state() { python3 "${FAKE_DIR}/state.py" "$@"; }
case "${args}" in
  *" auth can-i "*) echo "${FAKE_CAN_I:-yes}" ;;
  " cnpg promote "*) state promote "$4" ;;
  *" get cluster saddallar-db -o json "*) cat "${FAKE_DIR}/cluster.json" ;;
  *" get pods "*) state pods ;;
  *" get pvc "*) cat "${FAKE_DIR}/pvcs.json" ;;
  *" get nodes "*) cat "${FAKE_DIR}/nodes.json" ;;
  *" annotate cluster saddallar-db --overwrite cnpg.io/hibernation=on "*) state hibernate on ;;
  *" annotate cluster saddallar-db cnpg.io/hibernation- "*) state hibernate off ;;
  *) echo "fake kubectl: unexpected call: $*" >&2; exit 97 ;;
esac
EOF
# The plugin must be on PATH (command -v); the fake kubectl handles the call.
printf '#!/usr/bin/env bash\nexit 0\n' > "${WORK}/bin/kubectl-cnpg"
chmod +x "${WORK}/bin/kubectl" "${WORK}/bin/kubectl-cnpg"

# Fixtures: the same healthy() snapshots the verdict unit tests use.
write_fixtures() {
  local dir="$1" profile="$2"
  mkdir -p "${dir}"
  PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="${SCRIPT_DIR}" python3 - "${dir}" "${profile}" <<'PY'
import json, sys
from pathlib import Path
from test_cnpg_runtime_verify import healthy

out, profile = Path(sys.argv[1]), sys.argv[2]
snap = healthy(profile)
snap["cluster"]["metadata"] = {"name": "saddallar-db", "annotations": {}}
for node in snap["nodes"]["items"]:
    node["status"] = {"conditions": [{"type": "Ready", "status": "True"}]}
    node["spec"] = {}
    node["metadata"]["labels"]["kubernetes.io/hostname"] = node["metadata"]["name"]
(out / "cluster.json").write_text(json.dumps(snap["cluster"]))
(out / "pods.json").write_text(json.dumps(snap["pods"]))
(out / "pvcs.json").write_text(json.dumps(snap["pvcs"]))
(out / "nodes.json").write_text(json.dumps(snap["nodes"]))
report = {"result": "PASS", "expected_profile": profile,
          "current_primary": snap["cluster"]["status"]["currentPrimary"],
          "replication": snap["pg"]["replication"]}
(out / "report.json").write_text(json.dumps(report))
PY
  # Fake cluster state transitions driven by the two mutating calls.
  cat > "${dir}/state.py" <<'PY'
import json, os, sys
from pathlib import Path

d = Path(os.environ["FAKE_DIR"])
cluster = json.loads((d / "cluster.json").read_text())
action = sys.argv[1]
if action == "pods":
    hibernated = any(c.get("type") == "cnpg.io/hibernation" and c.get("status") == "True"
                     for c in cluster["status"].get("conditions", []))
    empty = hibernated and os.environ.get("FAKE_PODS_STAY") != "1"
    print(json.dumps({"items": []} if empty else json.loads((d / "pods.json").read_text())))
    raise SystemExit(0)
if action == "promote":
    if os.environ.get("FAKE_PROMOTE_NOOP") != "1":
        cluster["status"]["currentPrimary"] = cluster["status"]["targetPrimary"] = sys.argv[2]
    print(f"{sys.argv[2]} promoted")
elif action == "hibernate":
    annotations = cluster["metadata"].setdefault("annotations", {})
    conditions = [c for c in cluster["status"].get("conditions", []) if c.get("type") != "cnpg.io/hibernation"]
    if sys.argv[2] == "on":
        annotations["cnpg.io/hibernation"] = "on"
        conditions.append({"type": "cnpg.io/hibernation", "status": "True"})
    else:
        annotations.pop("cnpg.io/hibernation", None)
    cluster["status"]["conditions"] = conditions
(d / "cluster.json").write_text(json.dumps(cluster))
PY
}

# Case tree: a copy of cloudnative-pg with a scripted verifier. Preflight
# labels answer FAKE_PREFLIGHT (P/F) and write report.json; wait rounds replay
# the sequence file.
new_case() {
  local name="$1" profile="${2:-ha-sync}"
  case_dir="${WORK}/${name}"
  write_fixtures "${case_dir}" "${profile}"
  mkdir -p "${case_dir}/tree/k3s/database"
  cp -r "${REPO_ROOT}/k3s/database/cloudnative-pg" "${case_dir}/tree/k3s/database/"
  find "${case_dir}/tree" -name __pycache__ -prune -exec rm -rf {} +
  : > "${case_dir}/calls.log"
  : > "${case_dir}/verifier.log"
  : > "${case_dir}/sequence"
  cat > "${case_dir}/tree/k3s/database/cloudnative-pg/scripts/verify-cnpg-runtime.sh" <<'EOF'
#!/usr/bin/env bash
echo "verifier $*" >> "${FAKE_DIR}/verifier.log"
[[ " $* " == *" --diagnostics-only "* ]] && { echo diagnostics; exit 0; }
[[ " $* " == *" --expect-from=live "* ]] || { echo "SUMMARY: FAIL(wrong expectation)"; exit 1; }
report_dir="" label=""
for arg in "$@"; do
  case "${arg}" in --report-dir=*) report_dir="${arg#*=}" ;; --label=*) label="${arg#*=}" ;; esac
done
if [[ "${label}" == *-preflight ]]; then
  cp "${FAKE_DIR}/report.json" "${report_dir}/${label}-report.json"
  [[ "${FAKE_PREFLIGHT:-P}" == "P" ]] && { echo "SUMMARY: PASS"; exit 0; }
  echo "SUMMARY: FAIL(pg.sync_state)"; exit 1
fi
next="$(head -n 1 "${FAKE_DIR}/sequence")"; sed -i '1d' "${FAKE_DIR}/sequence"
[[ "${next}" == "P" ]] && { echo "REPLICATION-MODE: PASS(sync)"; echo "SUMMARY: PASS"; exit 0; }
echo "REPLICATION-MODE: FAIL(sync)"; echo "SUMMARY: FAIL(cluster.ready_instances)"; exit 1
EOF
}

edit_json() {
  python3 - "$1" "$2" <<'PY'
import json, sys
path = sys.argv[1]
doc = json.load(open(path))
exec(sys.argv[2], {"doc": doc})
json.dump(doc, open(path, "w"))
PY
}

run_ops() {
  local script="$1"; shift
  local -a env_args=()
  while [[ $# -gt 0 && "$1" == *=* ]]; do env_args+=("$1"); shift; done
  env -u OPS_TARGET_INSTANCE PATH="${WORK}/bin:${PATH}" FAKE_DIR="${case_dir}" FAKE_CONTEXT="${CONTEXT}" \
    KUBE_CONTEXT="${CONTEXT}" KUBE_NAMESPACE=saddallar CI_PROJECT_DIR="${case_dir}/tree" \
    CNPG_POLL_INTERVAL_SECONDS=1 CNPG_SWITCHOVER_SECONDS=8 CNPG_HIBERNATE_SECONDS=3 CNPG_RESUME_SECONDS=8 \
    "${env_args[@]}" \
    bash "${case_dir}/tree/k3s/database/cloudnative-pg/scripts/${script}" "$@" > "${case_dir}/out.log" 2>&1
}

expect() {
  if eval "$2"; then
    echo "PASS $1"
  else
    echo "FAIL $1: $2" >&2
    sed 's/^/    /' "${case_dir}/out.log" >&2
    failures=$((failures + 1))
  fi
}

promotes() { grep -c " cnpg promote " "${case_dir}/calls.log" || true; }
annotates() { grep -c " annotate " "${case_dir}/calls.log" || true; }
mutations() { grep -v " auth can-i " "${case_dir}/calls.log" | grep -Ec " (apply|patch|delete|exec|edit|label|scale|rollout|cordon|drain|replace|create) " || true; }
last_line() { tail -n 1 "${case_dir}/out.log"; }

# --------------------------------------------------------------- switchover
new_case so-happy
printf 'P\nP\nP\n' > "${case_dir}/sequence"
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 || rc=$?
expect "switchover: happy path succeeds" '[[ ${rc} -eq 0 ]] && grep -q "Switchover verified: primary is saddallar-db-2." "${case_dir}/out.log"'
expect "switchover: exactly one promote with pinned context and namespace" '[[ $(promotes) -eq 1 ]] && grep -Fq "kubectl cnpg promote saddallar-db saddallar-db-2 -n saddallar --context ${CONTEXT}" "${case_dir}/calls.log"'
expect "switchover: preflight verifier runs before the promote" '[[ $(grep -c -- "--label=switchover-preflight" "${case_dir}/verifier.log") -eq 1 ]]'
expect "switchover: three live passes after the promote" '[[ $(grep -c -- "--label=switchover-[0-9]" "${case_dir}/verifier.log") -eq 3 ]]'
expect "switchover: no other mutation" '[[ $(mutations) -eq 0 && $(annotates) -eq 0 ]]'
expect "switchover: RESULT all OK" '[[ "$(last_line)" == "RESULT: preflight=OK, promote=OK, verify=OK" ]]'

new_case so-async ha-async
printf 'P\nP\nP\n' > "${case_dir}/sequence"
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-3 || rc=$?
expect "switchover: ha-async target needs no quorum state" '[[ ${rc} -eq 0 && $(promotes) -eq 1 ]]'

for target in "" "saddallar-db" "saddallar-db-2;id" "other-db-2" "saddallar-db-x"; do
  new_case "so-bad-target-${#target}"
  rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE="${target}" || rc=$?
  expect "switchover: target '${target}' is refused before anything" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && [[ ! -s "${case_dir}/verifier.log" ]] && grep -q "OPS_TARGET_INSTANCE must name" "${case_dir}/out.log"'
done
expect "switchover: refusal RESULT" '[[ "$(last_line)" == "RESULT: preflight=FAIL, promote=NOT_RUN, verify=NOT_RUN" ]]'

new_case so-no-plugin
rm "${WORK}/bin/kubectl-cnpg"
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 || rc=$?
printf '#!/usr/bin/env bash\nexit 0\n' > "${WORK}/bin/kubectl-cnpg"; chmod +x "${WORK}/bin/kubectl-cnpg"
expect "switchover: missing plugin fails closed" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && grep -q "kubectl-cnpg plugin is not installed" "${case_dir}/out.log"'

new_case so-rbac
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 FAKE_CAN_I=no || rc=$?
expect "switchover: missing RBAC fails before the promote" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && grep -q "lacks" "${case_dir}/out.log"'
expect "switchover: checks patch on clusters/status" 'new_case so-rbac-list; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 || true; grep -q "auth can-i patch clusters.postgresql.cnpg.io --subresource=status" "${case_dir}/calls.log"'

new_case so-verifier-fail
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 FAKE_PREFLIGHT=F || rc=$?
expect "switchover: verifier FAIL refuses the promote" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && grep -q "Live verifier must PASS" "${case_dir}/out.log"'

new_case so-hibernated
edit_json "${case_dir}/cluster.json" 'doc["metadata"]["annotations"]["cnpg.io/hibernation"] = "on"'
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 || rc=$?
expect "switchover: hibernated cluster is refused" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && grep -q "cnpg-resume" "${case_dir}/out.log"'

new_case so-primary
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-1 || rc=$?
expect "switchover: target that is already primary is refused" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && grep -q "already the primary" "${case_dir}/out.log"'

new_case so-unknown
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-9 || rc=$?
expect "switchover: unknown instance is refused" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && grep -q "not an instance Pod" "${case_dir}/out.log"'

new_case so-not-ready
edit_json "${case_dir}/pods.json" '[p["status"]["conditions"][0].update(status="False") for p in doc["items"] if p["metadata"]["name"] == "saddallar-db-2"]'
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 || rc=$?
expect "switchover: not Ready target is refused" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && grep -q "Running, Ready replica" "${case_dir}/out.log"'

for fenced in '["saddallar-db-2"]' '["*"]'; do
  new_case "so-fenced-${#fenced}"
  edit_json "${case_dir}/cluster.json" "doc['metadata']['annotations']['cnpg.io/fencedInstances'] = '${fenced}'"
  rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 || rc=$?
  expect "switchover: fenced ${fenced} target is refused" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && grep -q "is fenced" "${case_dir}/out.log"'
done

for state in async potential sync; do
  new_case "so-sync-${state}"
  edit_json "${case_dir}/report.json" "[r.update(sync_state='${state}') for r in doc['replication'] if r['application_name'] == 'saddallar-db-2']"
  rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 || rc=$?
  expect "switchover: ha-sync target in ${state} (not quorum) is refused" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && grep -q "not a quorum standby" "${case_dir}/out.log"'
done

new_case so-post-fail
printf 'P\nF\nP\nP\nF\nF\nF\nF\nF\nF\nF\nF\n' > "${case_dir}/sequence"
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 || rc=$?
expect "switchover: failed post-verify fails the job" '[[ ${rc} -ne 0 ]] && grep -q "No automatic switch back" "${case_dir}/out.log"'
expect "switchover: failed post-verify never promotes again" '[[ $(promotes) -eq 1 && $(mutations) -eq 0 && $(annotates) -eq 0 ]]'
expect "switchover: failed post-verify collects diagnostics" 'grep -q -- "--diagnostics-only" "${case_dir}/verifier.log"'
expect "switchover: failed post-verify RESULT" '[[ "$(last_line)" == "RESULT: preflight=OK, promote=OK, verify=FAIL(cluster.ready_instances)" ]]'

new_case so-wrong-primary
printf 'P\nP\nP\n' > "${case_dir}/sequence"
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 FAKE_PROMOTE_NOOP=1 || rc=$?
expect "switchover: healthy cluster with the old primary still fails" '[[ ${rc} -ne 0 && $(promotes) -eq 1 ]] && [[ "$(last_line)" == "RESULT: preflight=OK, promote=OK, verify=FAIL(primary is saddallar-db-1, expected saddallar-db-2)" ]]'

new_case so-context
rc=0; run_ops ops-cnpg-switchover.sh OPS_TARGET_INSTANCE=saddallar-db-2 FAKE_CONTEXT=other || rc=$?
expect "switchover: mismatched kubectl context is refused first" '[[ ${rc} -ne 0 && $(promotes) -eq 0 ]] && [[ ! -s "${case_dir}/verifier.log" ]]'

# -------------------------------------------------------------- hibernation
new_case hib-on
rc=0; run_ops ops-cnpg-hibernation.sh on || rc=$?
expect "hibernate: succeeds when Pods are gone and PVCs are kept" '[[ ${rc} -eq 0 ]] && grep -q "condition=True pods=0 pvcs=3" "${case_dir}/out.log"'
expect "hibernate: exactly one annotate, nothing else mutates" '[[ $(annotates) -eq 1 && $(mutations) -eq 0 && $(promotes) -eq 0 ]]'
expect "hibernate: preflight verifier ran" 'grep -q -- "--label=hibernate-preflight" "${case_dir}/verifier.log"'
expect "hibernate: RESULT all OK" '[[ "$(last_line)" == "RESULT: action=on, preflight=OK, annotate=OK, wait=OK" ]]'

new_case hib-on-already
edit_json "${case_dir}/cluster.json" 'doc["metadata"]["annotations"]["cnpg.io/hibernation"] = "on"'
rc=0; run_ops ops-cnpg-hibernation.sh on || rc=$?
expect "hibernate: already hibernated is refused" '[[ ${rc} -ne 0 && $(annotates) -eq 0 ]] && grep -q "already hibernated" "${case_dir}/out.log"'

new_case hib-on-unhealthy
rc=0; run_ops ops-cnpg-hibernation.sh FAKE_PREFLIGHT=F on || rc=$?
expect "hibernate: verifier FAIL refuses the annotation" '[[ ${rc} -ne 0 && $(annotates) -eq 0 ]]'

new_case hib-on-stuck
rc=0; run_ops ops-cnpg-hibernation.sh FAKE_PODS_STAY=1 on || rc=$?
expect "hibernate: Pods that stay fail the job without a revert" '[[ ${rc} -ne 0 && $(annotates) -eq 1 ]] && grep -q "No automatic revert" "${case_dir}/out.log"'
expect "hibernate: stuck RESULT" '[[ "$(last_line)" == "RESULT: action=on, preflight=OK, annotate=OK, wait=FAIL(hibernation not complete within 3s)" ]]'

new_case hib-on-pvc-lost
echo '{"items": []}' > "${case_dir}/pvcs.json"
rc=0; run_ops ops-cnpg-hibernation.sh on || rc=$?
expect "hibernate: without retained PVCs it is not reported complete" '[[ ${rc} -ne 0 && $(annotates) -eq 1 ]] && grep -q "pvcs=0" "${case_dir}/out.log"'

new_case hib-bad-action
rc=0; run_ops ops-cnpg-hibernation.sh sideways || rc=$?
expect "hibernation: unknown action is refused" '[[ ${rc} -ne 0 && $(annotates) -eq 0 ]] && grep -q "Usage" "${case_dir}/out.log"'

hibernated_case() {
  new_case "$1" "${2:-ha-sync}"
  edit_json "${case_dir}/cluster.json" 'doc["metadata"]["annotations"]["cnpg.io/hibernation"] = "on"; doc["status"]["conditions"].append({"type": "cnpg.io/hibernation", "status": "True"})'
}

hibernated_case resume
printf 'P\nP\nP\n' > "${case_dir}/sequence"
rc=0; run_ops ops-cnpg-hibernation.sh off || rc=$?
expect "resume: succeeds after three live passes" '[[ ${rc} -eq 0 && $(grep -c -- "--label=resume-[0-9]" "${case_dir}/verifier.log") -eq 3 ]]'
expect "resume: removes the annotation exactly once" '[[ $(annotates) -eq 1 ]] && grep -q "annotate cluster saddallar-db cnpg.io/hibernation-" "${case_dir}/calls.log"'
expect "resume: checks the HA DB nodes first" '[[ $(grep -n "get nodes -l database=postgres" "${case_dir}/calls.log" | cut -d: -f1) -lt $(grep -n " annotate " "${case_dir}/calls.log" | cut -d: -f1) ]]'
expect "resume: RESULT all OK" '[[ "$(last_line)" == "RESULT: action=off, preflight=OK, annotate=OK, wait=OK" ]]'

hibernated_case resume-single single
printf 'P\nP\nP\n' > "${case_dir}/sequence"
rc=0; run_ops ops-cnpg-hibernation.sh off || rc=$?
expect "resume: single profile checks the designated node" '[[ ${rc} -eq 0 ]] && grep -q "get nodes -l database-single=primary" "${case_dir}/calls.log"'

new_case resume-not-hibernated
rc=0; run_ops ops-cnpg-hibernation.sh off || rc=$?
expect "resume: not hibernated is refused" '[[ ${rc} -ne 0 && $(annotates) -eq 0 ]] && grep -q "is not hibernated" "${case_dir}/out.log"'

hibernated_case resume-node-down
edit_json "${case_dir}/nodes.json" 'doc["items"][2]["status"]["conditions"][0]["status"] = "Unknown"'
rc=0; run_ops ops-cnpg-hibernation.sh off || rc=$?
expect "resume: a DB node that is not Ready refuses the resume" '[[ ${rc} -ne 0 && $(annotates) -eq 0 ]] && grep -q "start them before resuming" "${case_dir}/out.log"'

hibernated_case resume-fail
printf 'P\nP\nF\nF\nF\nF\nF\nF\nF\nF\nF\n' > "${case_dir}/sequence"
rc=0; run_ops ops-cnpg-hibernation.sh off || rc=$?
expect "resume: failed wait fails the job without re-hibernating" '[[ ${rc} -ne 0 && $(annotates) -eq 1 ]] && ! grep -q "hibernation=on" "${case_dir}/calls.log"'
expect "resume: failed wait RESULT and diagnostics" '[[ "$(last_line)" == "RESULT: action=off, preflight=OK, annotate=OK, wait=FAIL(cluster.ready_instances)" ]] && grep -q -- "--diagnostics-only" "${case_dir}/verifier.log"'

if [[ "${failures}" -ne 0 ]]; then
  echo "${failures} CNPG ops behaviour test(s) failed." >&2
  exit 1
fi
echo "CNPG ops behaviour tests passed."
