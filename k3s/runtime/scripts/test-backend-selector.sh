#!/usr/bin/env bash

# Offline assertion for the Backend component selector in the full runtime graph.
# It evaluates rendered resource metadata without contacting a Kubernetes API.
set +xv
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
LOW_GENERATED="${REPO_ROOT}/k3s/runtime/overlays/low-cost/.generated"
HA_GENERATED="${REPO_ROOT}/k3s/runtime/overlays/ha/.generated"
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

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/runtime-backend-selector.XXXXXX")"
trap cleanup EXIT INT TERM

mkdir -m 700 "${LOW_GENERATED}" "${HA_GENERATED}"
for generated_dir in "${LOW_GENERATED}" "${HA_GENERATED}"; do
  printf '%s\n' \
    'SPRING_PROFILES_ACTIVE=prod' \
    'TEST_RUNTIME_CONFIG=backend-selector-test' \
    > "${generated_dir}/backend.config.env"
  printf '%s\n' \
    'JWT_SECRET=G5_SELECTOR_DUMMY_BACKEND_SECRET' \
    'GOOGLE_CLIENT_SECRET=G5_SELECTOR_DUMMY_GOOGLE_SECRET' \
    'APPKEY_ENC_KEY_V1=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=' \
    > "${generated_dir}/backend.secret.env"
  printf '%s\n' 'password=G5_SELECTOR_DUMMY_REDIS_PASSWORD' \
    > "${generated_dir}/redis.secret.env"
  chmod 600 \
    "${generated_dir}/backend.config.env" \
    "${generated_dir}/backend.secret.env" \
    "${generated_dir}/redis.secret.env"
done

for profile in low-cost ha; do
  kubectl kustomize "${REPO_ROOT}/k3s/runtime/overlays/${profile}" \
    > "${WORK_DIR}/${profile}.yaml"

  python3 - "${WORK_DIR}/${profile}.yaml" "$profile" <<'PY'
import sys
from pathlib import Path

import yaml

rendered_path, profile = sys.argv[1:]
documents = [
    document
    for document in yaml.safe_load_all(Path(rendered_path).read_text())
    if document
]
label_key = "saddallar.io/runtime-component"

selected = [
    document
    for document in documents
    if document.get("metadata", {}).get("labels", {}).get(label_key) == "backend"
]
if len(selected) != 6:
    raise AssertionError(f"Backend selector matched {len(selected)} resources, expected 6.")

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

backend_config = one("ConfigMap", "saddallar-backend-config-")
backend_secret = one("Secret", "saddallar-backend-secret-")
backend = one("Deployment", "backend")
backend_service = one("Service", "backend-service")
backend_service_monitor = one("ServiceMonitor", "saddallar-backend")
backend_ingress = one("Ingress", "backend-ingress")

for resource in (backend_config, backend_secret, backend, backend_service, backend_service_monitor, backend_ingress):
    if resource["metadata"].get("labels", {}).get(label_key) != "backend":
        raise AssertionError("Backend-owned resource is missing the Backend component label.")

if backend_service_monitor["metadata"].get("namespace") != "saddallar":
    raise AssertionError("Backend ServiceMonitor namespace changed unexpectedly.")
if backend_service_monitor["metadata"].get("labels", {}).get("release") != "monitoring-agent":
    raise AssertionError("Backend ServiceMonitor no longer matches the PrometheusAgent selector.")
if backend_service_monitor["spec"].get("selector", {}).get("matchLabels") != backend_service["metadata"].get("labels"):
    raise AssertionError("Backend ServiceMonitor no longer selects the Backend Service.")
if backend_service_monitor["spec"].get("endpoints") != [{
    "port": "management", "path": "/actuator/prometheus", "interval": "30s"
}]:
    raise AssertionError("Backend ServiceMonitor scrape endpoint changed unexpectedly.")

redis_secret = next(
    document
    for document in documents
    if document.get("kind") == "Secret"
    and document.get("metadata", {}).get("name", "").startswith("saddallar-redis-secret-")
)
redis = next(
    document
    for document in documents
    if document.get("kind") == "Deployment"
    and document.get("metadata", {}).get("name") == "redis"
)
redis_service = next(
    document
    for document in documents
    if document.get("kind") == "Service"
    and document.get("metadata", {}).get("name") == "saddallar-redis"
)
for resource in (redis_secret, redis, redis_service):
    if resource.get("metadata", {}).get("labels", {}).get(label_key) == "backend":
        raise AssertionError("Redis-owned resource has the Backend component label.")
if any(document in selected for document in (redis_secret, redis, redis_service)):
    raise AssertionError("Redis-owned resource was selected by the Backend component label.")

if backend["spec"].get("replicas") != (1 if profile == "low-cost" else 3):
    raise AssertionError("Backend replica contract changed unexpectedly.")
if backend["spec"]["template"]["spec"]["containers"][0]["image"] != "backend":
    raise AssertionError("Backend logical image changed before CI image injection.")

env_from = backend["spec"]["template"]["spec"]["containers"][0]["envFrom"]
config_refs = [
    entry.get("configMapRef", {}).get("name")
    for entry in env_from
    if entry.get("configMapRef")
]
secret_refs = [
    entry.get("secretRef", {}).get("name")
    for entry in env_from
    if entry.get("secretRef")
]
if config_refs != [backend_config["metadata"]["name"]]:
    raise AssertionError("Backend ConfigMap reference was not hash-transformed.")
if secret_refs != [backend_secret["metadata"]["name"]]:
    raise AssertionError("Backend Secret reference was not hash-transformed.")

env = {
    entry["name"]: entry
    for entry in backend["spec"]["template"]["spec"]["containers"][0]["env"]
}
if env["SPRING_DATA_REDIS_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"] != redis_secret["metadata"]["name"]:
    raise AssertionError("Backend and Redis use different Redis Secret generations.")
if env["SPRING_DATASOURCE_USERNAME"]["valueFrom"]["secretKeyRef"]["name"] != "saddallar-db-app":
    raise AssertionError("CloudNativePG DB username Secret ownership changed.")
if env["SPRING_DATASOURCE_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"] != "saddallar-db-app":
    raise AssertionError("CloudNativePG DB password Secret ownership changed.")
if env["OUTBOX_RELAY_INSTANCE_ID"]["valueFrom"]["fieldRef"]["fieldPath"] != "metadata.name":
    raise AssertionError("Outbox Relay identity reference changed.")
PY
done

echo "Backend component selector graph: PASS"
