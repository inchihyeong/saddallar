#!/usr/bin/env bash
set +xv
set -euo pipefail
umask 077

ROOT_DIR="${CI_PROJECT_DIR:-$(pwd)}"
WORKLOAD_DIR="${ROOT_DIR}/k3s/infra/kafka/workload"
BOOTSTRAP_DIR="${ROOT_DIR}/k3s/infra/kafka/bootstrap"
VERIFY_SCRIPT="${ROOT_DIR}/k3s/infra/kafka/scripts/verify-render.sh"

WORKLOAD_RENDERED="$(mktemp)"
BOOTSTRAP_RENDERED="$(mktemp)"
cleanup_validation() {
  local cleanup_status=0
  rm -f -- "$WORKLOAD_RENDERED" || cleanup_status=1
  rm -f -- "$BOOTSTRAP_RENDERED" || cleanup_status=1
  if [[ "$cleanup_status" -ne 0 ]]; then
    echo "Kafka validation temporary-file cleanup failed." >&2
  fi
  return "$cleanup_status"
}
trap cleanup_validation EXIT INT TERM

kubectl kustomize "$WORKLOAD_DIR" > "$WORKLOAD_RENDERED"
kubectl kustomize "$BOOTSTRAP_DIR" > "$BOOTSTRAP_RENDERED"

# The existing verifier asserts the Kafka image, quorum, listeners, NodePorts,
# PVCs, and resource policy for the workload graph.
chmod +x "$VERIFY_SCRIPT"
bash "$VERIFY_SCRIPT" "$WORKLOAD_DIR"

workload_kind_count() {
  awk -v expected_kind="$1" \
    '$1 == "kind:" && $2 == expected_kind { count++ } END { print count + 0 }' \
    "$WORKLOAD_RENDERED"
}

[[ "$(workload_kind_count Service)" -eq 4 ]] || {
  echo "Kafka workload must render exactly four Services." >&2
  exit 1
}
[[ "$(workload_kind_count StatefulSet)" -eq 3 ]] || {
  echo "Kafka workload must render exactly three StatefulSets." >&2
  exit 1
}
if grep -Eq '^kind: (Namespace|Role|RoleBinding)$' "$WORKLOAD_RENDERED"; then
  echo "Kafka workload must not render bootstrap resources." >&2
  exit 1
fi

grep -q '^kind: Namespace$' "$BOOTSTRAP_RENDERED"
grep -q '^kind: Role$' "$BOOTSTRAP_RENDERED"
grep -q '^kind: RoleBinding$' "$BOOTSTRAP_RENDERED"
grep -q '^kind: ServiceAccount$' "$BOOTSTRAP_RENDERED"

# kafka-deploy runs as the dedicated gitlab-cd/kafka-deployer ServiceAccount.
BOOTSTRAP_FILE="$BOOTSTRAP_RENDERED" python3 - <<'PY'
import os

import yaml

with open(os.environ["BOOTSTRAP_FILE"], "r", encoding="utf-8") as stream:
    documents = [doc for doc in yaml.safe_load_all(stream) if doc]


def find(kind, name, namespace):
    for doc in documents:
        metadata = doc.get("metadata", {})
        if (
            doc.get("kind") == kind
            and metadata.get("name") == name
            and metadata.get("namespace") == namespace
        ):
            return doc
    raise AssertionError(f"{kind} {namespace}/{name} is missing from bootstrap")


find("ServiceAccount", "kafka-deployer", "gitlab-cd")
binding = find("RoleBinding", "kafka-deployer", "kafka")
assert binding["roleRef"] == {
    "apiGroup": "rbac.authorization.k8s.io",
    "kind": "Role",
    "name": "kafka-deployer",
}, "kafka-deployer RoleBinding must reference the kafka-deployer Role"
subjects = {
    (subject.get("kind"), subject.get("namespace"), subject.get("name"))
    for subject in binding.get("subjects", [])
}
assert ("ServiceAccount", "gitlab-cd", "kafka-deployer") in subjects, (
    "kafka-deployer RoleBinding must bind gitlab-cd/kafka-deployer"
)
# default stays only for the documented transition; nothing else may be bound.
assert subjects <= {
    ("ServiceAccount", "gitlab-cd", "kafka-deployer"),
    ("ServiceAccount", "gitlab-cd", "default"),
}, "kafka-deployer RoleBinding has unexpected subjects"
PY
echo "Kafka manifest validation passed without Kubernetes access."
