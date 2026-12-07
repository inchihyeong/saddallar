#!/usr/bin/env bash

# Offline assertion for the Redis component selector in the full runtime graph.
# It evaluates rendered resource metadata without contacting a Kubernetes API.
set +xv
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
LOW_OVERLAY="${REPO_ROOT}/k3s/runtime/overlays/low-cost"
HA_OVERLAY="${REPO_ROOT}/k3s/runtime/overlays/ha"
LOW_GENERATED="${LOW_OVERLAY}/.generated"
HA_GENERATED="${HA_OVERLAY}/.generated"
WORK_DIR=""

fail() {
  echo "$1" >&2
  exit 1
}

command -v kubectl >/dev/null 2>&1 || fail "kubectl is required for offline Kustomize rendering."
command -v python3 >/dev/null 2>&1 || fail "python3 with PyYAML is required for selector assertions."
python3 -c 'import yaml' >/dev/null 2>&1 || fail "PyYAML is required for selector assertions."
[[ ! -e "${LOW_GENERATED}" ]] || fail "Refusing to overwrite existing low-cost .generated input."
[[ ! -e "${HA_GENERATED}" ]] || fail "Refusing to overwrite existing ha .generated input."

cleanup() {
  rm -f -- \
    "${LOW_GENERATED}/backend.config.env" \
    "${LOW_GENERATED}/backend.secret.env" \
    "${LOW_GENERATED}/redis.secret.env" \
    "${HA_GENERATED}/backend.config.env" \
    "${HA_GENERATED}/backend.secret.env" \
    "${HA_GENERATED}/redis.secret.env"
  rmdir "${LOW_GENERATED}" "${HA_GENERATED}" 2>/dev/null || true
  [[ -n "${WORK_DIR}" ]] || return
  rm -f -- "${WORK_DIR}"/*.yaml
  rmdir "${WORK_DIR}" 2>/dev/null || true
}

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/runtime-redis-selector.XXXXXX")"
trap cleanup EXIT INT TERM

mkdir -m 700 "${LOW_GENERATED}" "${HA_GENERATED}"
for generated_dir in "${LOW_GENERATED}" "${HA_GENERATED}"; do
  printf '%s\n' \
    'SPRING_PROFILES_ACTIVE=prod' \
    'TEST_RUNTIME_CONFIG=selector-test' \
    > "${generated_dir}/backend.config.env"
  printf '%s\n' \
    'JWT_SECRET=G4_SELECTOR_DUMMY_BACKEND_SECRET' \
    'GOOGLE_CLIENT_SECRET=G4_SELECTOR_DUMMY_GOOGLE_SECRET' \
    'APPKEY_ENC_KEY_V1=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=' \
    > "${generated_dir}/backend.secret.env"
  printf '%s\n' 'password=G4_SELECTOR_DUMMY_REDIS_PASSWORD' \
    > "${generated_dir}/redis.secret.env"
  chmod 600 \
    "${generated_dir}/backend.config.env" \
    "${generated_dir}/backend.secret.env" \
    "${generated_dir}/redis.secret.env"
done

for profile in low-cost ha; do
  kubectl kustomize "${REPO_ROOT}/k3s/runtime/overlays/${profile}" \
    > "${WORK_DIR}/${profile}.yaml"

  python3 - "${WORK_DIR}/${profile}.yaml" <<'PY'
import sys
from pathlib import Path

import yaml

documents = [
    document
    for document in yaml.safe_load_all(Path(sys.argv[1]).read_text())
    if document
]
label_key = "saddallar.io/runtime-component"

selected = [
    document
    for document in documents
    if document.get("metadata", {}).get("labels", {}).get(label_key) == "redis"
]

if len(selected) != 3:
    raise AssertionError(f"Redis selector matched {len(selected)} resources, expected 3.")

def one(kind, name_prefix):
    matches = [
        document
        for document in selected
        if document.get("kind") == kind
        and document.get("metadata", {}).get("name", "").startswith(name_prefix)
    ]
    if len(matches) != 1:
        raise AssertionError(f"Expected one selected {kind}/{name_prefix} resource.")
    return matches[0]

redis_secret = one("Secret", "saddallar-redis-secret-")
redis_deployment = one("Deployment", "redis")
redis_service = one("Service", "saddallar-redis")

if redis_secret["metadata"]["name"] == "saddallar-redis-secret":
    raise AssertionError("Redis Secret must retain a generator hash suffix.")
if redis_deployment["metadata"]["name"] != "redis":
    raise AssertionError("Unexpected Redis Deployment name.")
if redis_service["metadata"]["name"] != "saddallar-redis":
    raise AssertionError("Unexpected Redis Service name.")
if redis_deployment["spec"].get("strategy", {}).get("type") != "Recreate":
    raise AssertionError("Redis Deployment must use Recreate strategy.")
if redis_deployment["spec"].get("replicas") != 1:
    raise AssertionError("Redis Deployment must remain single-replica.")
if redis_service["spec"].get("selector") != {"app": "redis"}:
    raise AssertionError("Redis Service app selector changed unexpectedly.")

redis_env = {
    entry["name"]: entry
    for entry in redis_deployment["spec"]["template"]["spec"]["containers"][0]["env"]
}
redis_ref = redis_env["REDIS_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"]
if redis_ref != redis_secret["metadata"]["name"]:
    raise AssertionError("Redis Deployment does not reference its generated Secret.")

backend = next(
    document
    for document in documents
    if document.get("kind") == "Deployment"
    and document.get("metadata", {}).get("name") == "backend"
)
backend_env = {
    entry["name"]: entry
    for entry in backend["spec"]["template"]["spec"]["containers"][0]["env"]
}
backend_ref = backend_env["SPRING_DATA_REDIS_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"]
if backend_ref != redis_secret["metadata"]["name"]:
    raise AssertionError("Backend and Redis reference different Redis Secret generations.")

for document in documents:
    if document in selected:
        continue
    if document.get("metadata", {}).get("labels", {}).get(label_key) == "redis":
        raise AssertionError("Backend-owned resource has the Redis component label.")
PY
done

echo "Redis component selector graph: PASS"
