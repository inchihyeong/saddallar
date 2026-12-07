#!/usr/bin/env bash
# Read-only post-rollout check for a stateless app Deployment.
#
#   verify-app-rollout.sh --preflight
#   verify-app-rollout.sh <deployment> <container> <expected-image> <port-name> <path> [<path>...]
#
# After `kubectl rollout status` succeeded, the deploy succeeds only when:
#   - the Deployment observed its latest generation and every replica is
#     updated, ready and available, with no Pods of an older ReplicaSet left;
#   - every Pod of the current ReplicaSet is Running and Ready, runs
#     <expected-image> (the container status, not only the template) and has
#     restartCount 0;
#   - GET <path> on <port-name> of every such Pod answers 2xx through the API
#     server Pod proxy (no exec, no port-forward, no extra Pod).
# --preflight checks the RBAC this needs; deploy scripts run it before apply
# so a deploy that cannot be verified is never started.
# Kubernetes access: auth can-i, get (including get --raw pod proxy), logs.
# On failure: diagnostics, exit 1. Nothing is rolled back; the previous Pods
# keep serving while a RollingUpdate cannot make progress.
set +xv
set -euo pipefail
umask 077

KUBE_NAMESPACE="${KUBE_NAMESPACE:-}"

fail() {
  echo "App rollout verification: $1" >&2
  exit 1
}

[[ -n "${KUBE_NAMESPACE}" ]] || fail "KUBE_NAMESPACE is required."
command -v python3 >/dev/null || fail "python3 is required."

kn() {
  kubectl -n "${KUBE_NAMESPACE}" "$@"
}

can_i() {
  local verb="$1" resource="$2" result
  local -a extra=()
  if [[ "${resource}" == */* ]]; then
    extra=(--subresource="${resource#*/}")
    resource="${resource%%/*}"
  fi
  result="$(kn auth can-i "${verb}" "${resource}" "${extra[@]}")"
  [[ "${result}" == "yes" ]] || fail "RBAC lacks ${verb} ${resource}${extra[*]:+ ${extra[*]}}; nothing was applied."
}

if [[ "${1:-}" == "--preflight" ]]; then
  can_i get deployments
  can_i list replicasets
  can_i list pods
  can_i get pods/proxy
  can_i get pods/log
  can_i list events
  echo "App rollout verification preflight passed."
  exit 0
fi

[[ $# -ge 5 ]] || fail "usage: verify-app-rollout.sh <deployment> <container> <expected-image> <port-name> <path>..."
DEPLOYMENT="$1" CONTAINER="$2" EXPECTED_IMAGE="$3" PORT_NAME="$4"
shift 4
PATHS=("$@")
[[ -n "${EXPECTED_IMAGE}" ]] || fail "expected image is empty."
for path in "${PATHS[@]}"; do
  [[ "${path}" =~ ^/[A-Za-z0-9/_.-]*$ ]] || fail "unsafe probe path: ${path}"
done

TMP_DIR="$(mktemp -d)"
trap 'rm -rf -- "${TMP_DIR}"' EXIT

diagnose() {
  echo "---- diagnostics for deployment/${DEPLOYMENT} (no rollback is performed) ----" >&2
  kn get deployment "${DEPLOYMENT}" -o wide >&2 || true
  kn get replicasets -l "$(selector)" -o wide >&2 || true
  kn get pods -l "$(selector)" -o wide >&2 || true
  kn get events --field-selector "involvedObject.kind=Pod" --sort-by=.lastTimestamp 2>/dev/null | tail -n 20 >&2 || true
  while read -r pod; do
    [[ -n "${pod}" ]] || continue
    echo "-- ${pod}: last 40 log lines (current, then previous if restarted)" >&2
    kn logs "${pod}" -c "${CONTAINER}" --tail=40 >&2 || true
    kn logs "${pod}" -c "${CONTAINER}" --tail=40 --previous >&2 2>/dev/null || true
  done < <(cat "${TMP_DIR}/pods.txt" 2>/dev/null || true)
}

selector() {
  python3 - "${TMP_DIR}/deployment.json" <<'PY'
import json, sys
labels = json.load(open(sys.argv[1]))["spec"]["selector"]["matchLabels"]
print(",".join(f"{k}={v}" for k, v in sorted(labels.items())))
PY
}

verify_failed() {
  echo "App rollout verification: $1" >&2
  diagnose
  exit 1
}

kn get deployment "${DEPLOYMENT}" -o json > "${TMP_DIR}/deployment.json" || fail "cannot read deployment/${DEPLOYMENT}."
kn get replicasets -l "$(selector)" -o json > "${TMP_DIR}/replicasets.json" || fail "cannot list ReplicaSets."
kn get pods -l "$(selector)" -o json > "${TMP_DIR}/all-pods.json" || fail "cannot list Pods."

# Select the Pods of the current ReplicaSet and check their state. Prints
# "<pod> <port-number>" per Pod on success; exits 1 with a reason otherwise.
if ! python3 - "${TMP_DIR}" "${DEPLOYMENT}" "${CONTAINER}" "${EXPECTED_IMAGE}" "${PORT_NAME}" \
    > "${TMP_DIR}/targets.txt" 2> "${TMP_DIR}/reason.txt" <<'PY'
import json, sys
from pathlib import Path

tmp, name, container, expected, port_name = sys.argv[1:6]
tmp = Path(tmp)
deployment = json.loads((tmp / "deployment.json").read_text())
replicasets = json.loads((tmp / "replicasets.json").read_text())["items"]
pods = json.loads((tmp / "all-pods.json").read_text())["items"]
(tmp / "pods.txt").write_text("\n".join(p["metadata"]["name"] for p in pods) + "\n")

def die(message):
    print(message, file=sys.stderr)
    raise SystemExit(1)

spec, status, meta = deployment["spec"], deployment.get("status", {}), deployment["metadata"]
replicas = spec.get("replicas", 1)
if status.get("observedGeneration", 0) < meta.get("generation", 0):
    die("the Deployment controller has not observed the latest generation.")
for field in ("updatedReplicas", "readyReplicas", "availableReplicas", "replicas"):
    if status.get(field, 0) != replicas:
        die(f"status.{field}={status.get(field, 0)}, expected {replicas} (old or unready Pods remain).")
template_images = [c.get("image") for c in spec["template"]["spec"]["containers"] if c["name"] == container]
if template_images != [expected]:
    die(f"Deployment template image is {template_images}, expected {expected}.")

revision = meta.get("annotations", {}).get("deployment.kubernetes.io/revision")
owned = [rs for rs in replicasets
         if any(o.get("kind") == "Deployment" and o.get("name") == name
                for o in rs["metadata"].get("ownerReferences", []))]
current = [rs for rs in owned if rs["metadata"].get("annotations", {}).get("deployment.kubernetes.io/revision") == revision]
if len(current) != 1:
    die(f"expected exactly one ReplicaSet at revision {revision}, found {len(current)}.")
pod_hash = current[0]["metadata"]["labels"].get("pod-template-hash")
live = [p for p in pods if not p["metadata"].get("deletionTimestamp")]
stale = [p["metadata"]["name"] for p in live if p["metadata"]["labels"].get("pod-template-hash") != pod_hash]
if stale:
    die(f"Pods of an older ReplicaSet are still running: {stale}.")
targets = [p for p in live if p["metadata"]["labels"].get("pod-template-hash") == pod_hash]
if len(targets) != replicas:
    die(f"{len(targets)} Pods in the current ReplicaSet, expected {replicas}.")

for pod in targets:
    pod_name = pod["metadata"]["name"]
    pod_status = pod.get("status", {})
    ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in pod_status.get("conditions", []))
    if pod_status.get("phase") != "Running" or not ready:
        die(f"{pod_name} is not Running and Ready.")
    statuses = [c for c in pod_status.get("containerStatuses", []) if c.get("name") == container]
    if len(statuses) != 1:
        die(f"{pod_name} has no status for container {container}.")
    state = statuses[0]
    if state.get("image") != expected or not state.get("imageID"):
        die(f"{pod_name} runs {state.get('image')}, expected {expected}.")
    if state.get("restartCount", 0) != 0:
        die(f"{pod_name} container {container} restarted {state['restartCount']} time(s).")
    ports = [p["containerPort"] for c in pod["spec"]["containers"] if c["name"] == container
             for p in c.get("ports", []) if p.get("name") == port_name]
    if len(ports) != 1:
        die(f"{pod_name} has no container port named {port_name}.")
    print(pod_name, ports[0])
PY
then
  verify_failed "$(cat "${TMP_DIR}/reason.txt")"
fi

while read -r pod port; do
  for path in "${PATHS[@]}"; do
    # Pod proxy through the API server; a non-2xx answer makes get --raw fail.
    if body="$(kn get --raw "/api/v1/namespaces/${KUBE_NAMESPACE}/pods/${pod}:${port}/proxy${path}" 2>&1)"; then
      echo "  ${pod} GET ${path}: ${body:0:200}"
    else
      verify_failed "${pod} GET ${path} did not answer 2xx: ${body:0:300}"
    fi
  done
done < "${TMP_DIR}/targets.txt"

echo "App rollout verified: deployment/${DEPLOYMENT} runs ${EXPECTED_IMAGE} on $(wc -l < "${TMP_DIR}/targets.txt") Pod(s), 0 restarts, ${PATHS[*]} OK."
