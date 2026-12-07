#!/usr/bin/env bash
# Offline behaviour tests for verify-app-rollout.sh (fake kubectl) plus the
# static contract of its use in the Backend/AI deploy scripts.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERIFY="${SCRIPT_DIR}/verify-app-rollout.sh"
WORK="$(mktemp -d)"
trap 'rm -rf -- "${WORK}"' EXIT
IMAGE="123.dkr.ecr.ap-northeast-2.amazonaws.com/4dollar/backend:abc123"
failures=0

mkdir -p "${WORK}/bin"
cat > "${WORK}/bin/kubectl" <<'EOF'
#!/usr/bin/env bash
echo "kubectl $*" >> "${FAKE_DIR}/calls.log"
args=" $* "
case "${args}" in
  *" auth can-i get pods --subresource=proxy "*) echo "${FAKE_CAN_PROXY:-yes}" ;;
  *" auth can-i "*) echo yes ;;
  *" get deployment backend -o json "*) cat "${FAKE_DIR}/deployment.json" ;;
  *" get replicasets -l app=backend -o json "*) cat "${FAKE_DIR}/replicasets.json" ;;
  *" get pods -l app=backend -o json "*) cat "${FAKE_DIR}/pods.json" ;;
  *" get --raw /api/v1/namespaces/saddallar/pods/"*)
    raw="${args#* --raw }"; raw="${raw% }"
    if grep -qxF "${raw}" "${FAKE_DIR}/raw-fail" 2>/dev/null; then
      echo 'Error from server (ServiceUnavailable): the server is currently unable to handle the request' >&2; exit 1
    fi
    echo '{"status":"UP"}' ;;
  *" get deployment backend -o wide "*|*" get replicasets "*|*" get pods "*|*" get events "*) echo "diag $*" ;;
  *" logs "*) echo "log line" ;;
  *) echo "fake kubectl: unexpected call: $*" >&2; exit 97 ;;
esac
EOF
chmod +x "${WORK}/bin/kubectl"

# Healthy fixture: 2 replicas at revision 3, one old ReplicaSet with no Pods.
new_case() {
  case_dir="${WORK}/$1"
  mkdir -p "${case_dir}"
  : > "${case_dir}/calls.log"
  python3 - "${case_dir}" "${IMAGE}" <<'PY'
import json, sys
from pathlib import Path
out, image = Path(sys.argv[1]), sys.argv[2]
owner = [{"kind": "Deployment", "name": "backend"}]
deployment = {
    "metadata": {"name": "backend", "generation": 7, "annotations": {"deployment.kubernetes.io/revision": "3"}},
    "spec": {"replicas": 2, "selector": {"matchLabels": {"app": "backend"}},
             "template": {"spec": {"containers": [{"name": "backend", "image": image}]}}},
    "status": {"observedGeneration": 7, "replicas": 2, "updatedReplicas": 2, "readyReplicas": 2, "availableReplicas": 2},
}
replicasets = {"items": [
    {"metadata": {"name": "backend-new", "ownerReferences": owner, "labels": {"pod-template-hash": "new"},
                  "annotations": {"deployment.kubernetes.io/revision": "3"}}},
    {"metadata": {"name": "backend-old", "ownerReferences": owner, "labels": {"pod-template-hash": "old"},
                  "annotations": {"deployment.kubernetes.io/revision": "2"}}},
]}
def pod(name, pod_hash="new"):
    return {"metadata": {"name": name, "labels": {"app": "backend", "pod-template-hash": pod_hash}},
            "spec": {"containers": [{"name": "backend", "ports": [{"name": "http", "containerPort": 8080},
                                                                  {"name": "management", "containerPort": 8081}]}]},
            "status": {"phase": "Running", "conditions": [{"type": "Ready", "status": "True"}],
                       "containerStatuses": [{"name": "backend", "image": image, "imageID": "sha256:x", "restartCount": 0}]}}
(out / "deployment.json").write_text(json.dumps(deployment))
(out / "replicasets.json").write_text(json.dumps(replicasets))
(out / "pods.json").write_text(json.dumps({"items": [pod("backend-new-a"), pod("backend-new-b")]}))
PY
}

edit_json() {
  python3 - "${case_dir}/$1" "$2" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1]))
exec(sys.argv[2], {"doc": doc, "json": json})
json.dump(doc, open(sys.argv[1], "w"))
PY
}

run_verify() {
  rc=0
  env PATH="${WORK}/bin:${PATH}" FAKE_DIR="${case_dir}" KUBE_NAMESPACE=saddallar "$@" > "${case_dir}/out.log" 2>&1 || rc=$?
}
run_backend() {
  run_verify bash "${VERIFY}" backend backend "${IMAGE}" management \
    /actuator/health/readiness /actuator/health/deploydb /actuator/health/deployredis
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
failed_with() { [[ ${rc} -ne 0 ]] && grep -q -- "$1" "${case_dir}/out.log"; }
never_mutates() { ! grep -Eq " (apply|patch|delete|exec|edit|annotate|label|scale|rollout|port-forward|run|create|cp|attach|debug) " "${case_dir}/calls.log"; }
raw_calls() { grep -c -- " get --raw " "${case_dir}/calls.log" || true; }

new_case happy; run_backend
expect "healthy rollout passes" '[[ ${rc} -eq 0 ]] && grep -q "App rollout verified: deployment/backend runs ${IMAGE} on 2 Pod(s)" "${case_dir}/out.log"'
expect "every Pod and path is probed through the Pod proxy" '[[ $(raw_calls) -eq 6 ]] && grep -q "get --raw /api/v1/namespaces/saddallar/pods/backend-new-b:8081/proxy/actuator/health/deploydb" "${case_dir}/calls.log"'
expect "verification never mutates" 'never_mutates'

new_case template-image; edit_json deployment.json 'doc["spec"]["template"]["spec"]["containers"][0]["image"] = "other:1"'; run_backend
expect "template image mismatch fails" 'failed_with "Deployment template image is"'

new_case pod-image; edit_json pods.json 'doc["items"][1]["status"]["containerStatuses"][0]["image"] = "old:1"'; run_backend
expect "running Pod image mismatch fails" 'failed_with "backend-new-b runs old:1"'

new_case no-image-id; edit_json pods.json 'doc["items"][0]["status"]["containerStatuses"][0]["imageID"] = ""'; run_backend
expect "container without a pulled image fails" 'failed_with "backend-new-a runs"'

new_case restart; edit_json pods.json 'doc["items"][0]["status"]["containerStatuses"][0]["restartCount"] = 1'; run_backend
expect "a restarted container fails" 'failed_with "restarted 1 time"'
expect "failure prints diagnostics with previous logs, no rollback" 'grep -q "no rollback is performed" "${case_dir}/out.log" && grep -q " logs backend-new-a -c backend --tail=40 --previous" "${case_dir}/calls.log" && never_mutates'
expect "no health probe after a state failure" '[[ $(raw_calls) -eq 0 ]]'

new_case not-ready; edit_json pods.json 'doc["items"][1]["status"]["conditions"][0]["status"] = "False"'; run_backend
expect "a Pod that is not Ready fails" 'failed_with "backend-new-b is not Running and Ready"'

new_case stale; edit_json pods.json 'doc["items"].append(json.loads(json.dumps(doc["items"][0]))); doc["items"][-1]["metadata"].update(name="backend-old-z", labels={"app": "backend", "pod-template-hash": "old"})'
run_backend
expect "old ReplicaSet Pods still running fail" 'failed_with "older ReplicaSet are still running"'

new_case terminating; edit_json pods.json 'doc["items"].append(json.loads(json.dumps(doc["items"][0]))); doc["items"][-1]["metadata"].update(name="backend-old-t", deletionTimestamp="now", labels={"app": "backend", "pod-template-hash": "old"})'
run_backend
expect "terminating old Pods are ignored" '[[ ${rc} -eq 0 ]]'

new_case updated; edit_json deployment.json 'doc["status"]["updatedReplicas"] = 1'; run_backend
expect "not all replicas updated fails" 'failed_with "status.updatedReplicas=1, expected 2"'

new_case generation; edit_json deployment.json 'doc["status"]["observedGeneration"] = 6'; run_backend
expect "unobserved generation fails" 'failed_with "has not observed the latest generation"'

new_case two-current; edit_json replicasets.json 'doc["items"][1]["metadata"]["annotations"]["deployment.kubernetes.io/revision"] = "3"'; run_backend
expect "ambiguous current ReplicaSet fails" 'failed_with "expected exactly one ReplicaSet at revision 3"'

new_case too-few; edit_json pods.json 'doc["items"].pop()'; run_backend
expect "fewer Pods than replicas fails" 'failed_with "1 Pods in the current ReplicaSet, expected 2"'

new_case db-down
echo "/api/v1/namespaces/saddallar/pods/backend-new-a:8081/proxy/actuator/health/deploydb" > "${case_dir}/raw-fail"
run_backend
expect "DB dependency DOWN (non-2xx) fails with diagnostics" 'failed_with "backend-new-a GET /actuator/health/deploydb did not answer 2xx" && grep -q "no rollback is performed" "${case_dir}/out.log"'

new_case port; run_verify bash "${VERIFY}" backend backend "${IMAGE}" metrics /actuator/health
expect "unknown port name fails" 'failed_with "has no container port named metrics"'

new_case path; run_verify bash "${VERIFY}" backend backend "${IMAGE}" management '/x?y=1'
expect "unsafe path is refused before any call" 'failed_with "unsafe probe path" && [[ ! -s "${case_dir}/calls.log" ]]'

new_case args; run_verify bash "${VERIFY}" backend backend "${IMAGE}" management
expect "missing path argument is refused" 'failed_with "usage:"'

new_case preflight; run_verify bash "${VERIFY}" --preflight
expect "preflight passes with the RBAC" '[[ ${rc} -eq 0 ]] && grep -q "auth can-i get pods --subresource=proxy" "${case_dir}/calls.log"'
new_case preflight-denied; run_verify env FAKE_CAN_PROXY=no bash "${VERIFY}" --preflight
expect "preflight without pods/proxy fails closed" 'failed_with "RBAC lacks get pods --subresource=proxy; nothing was applied."'

# ------------------------------------------------------------ static contract
case_dir="${WORK}/static"; mkdir -p "${case_dir}"; : > "${case_dir}/calls.log"
python3 - "${SCRIPT_DIR}" > "${case_dir}/out.log" 2>&1 <<'PY' && rc=0 || rc=$?
import re, sys
from pathlib import Path
d = Path(sys.argv[1])
verify = (d / "verify-app-rollout.sh").read_text()
# Read-only: only auth, get and logs through kn().
for line in verify.splitlines():
    for m in re.finditer(r"\bkn (\S+)", line):
        assert m.group(1) in {"auth", "get", "logs", '"$@"'}, line
assert not re.search(r"kubectl[^\n]*\b(apply|patch|delete|exec|port-forward|run|create)\b", verify)
for name, apply_line, calls in (
    ("deploy-backend-runtime.sh", "kubectl apply \\\n  --validate=false", ['verify-app-rollout.sh" backend backend "${BACKEND_IMAGE}" management',
                                                                           "/actuator/health/readiness /actuator/health/deploydb /actuator/health/deployredis"]),
    ("deploy-ai-runtime.sh", 'kubectl apply --validate=false -f "${RENDERED_RUNTIME}"', ['verify-app-rollout.sh" "${deployment_name}" "${deployment_name}" "${SERVICE_IMAGE}"'])):
    text = (d / name).read_text()
    apply_at = text.index(apply_line)
    assert text.index('verify-app-rollout.sh" --preflight') < apply_at, name
    rollout_at = text.index("rollout status", apply_at)
    for call in calls:
        assert rollout_at < text.index(call), (name, call)
manifest = (d.parents[1] / "backend" / "base" / "deployment.yaml").read_text()
assert "MANAGEMENT_ENDPOINT_HEALTH_GROUP_DEPLOYDB_INCLUDE\n              value: db" in manifest
assert "MANAGEMENT_ENDPOINT_HEALTH_GROUP_DEPLOYREDIS_INCLUDE\n              value: redis" in manifest
# The dependency groups are never part of readiness (DB outage must not empty the Service).
assert "path: /actuator/health/readiness" in manifest and "READINESS_INCLUDE" not in manifest
print("static contract ok")
PY
expect "deploy scripts: preflight before apply, verify after rollout, read-only verifier" '[[ ${rc} -eq 0 ]]'

if [[ "${failures}" -ne 0 ]]; then
  echo "${failures} app rollout verification test(s) failed." >&2
  exit 1
fi
echo "App rollout verification tests passed."
