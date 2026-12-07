#!/usr/bin/env bash

# Offline Kustomize graph test. It uses only dummy values and refuses to touch
# pre-existing .generated directories so it cannot remove operator material.
set +xv
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
LOW_OVERLAY="${REPO_ROOT}/k3s/runtime/overlays/low-cost"
HA_OVERLAY="${REPO_ROOT}/k3s/runtime/overlays/ha"
LOW_GENERATED="${LOW_OVERLAY}/.generated"
HA_GENERATED="${HA_OVERLAY}/.generated"
WORK_DIR=""
OWNERSHIP_SENTINEL="${LOW_GENERATED}/.g2.1-test-ownership-sentinel"

fail() {
  echo "$1" >&2
  exit 1
}

cleanup() {
  # The trap is registered only after both generated directories were proven
  # absent, so this sentinel can only be test-owned.
  rm -f -- "${OWNERSHIP_SENTINEL}"
  rm -f -- \
    "${LOW_GENERATED}/backend.config.env" \
    "${LOW_GENERATED}/backend.secret.env" \
    "${LOW_GENERATED}/redis.secret.env" \
    "${HA_GENERATED}/backend.config.env" \
    "${HA_GENERATED}/backend.secret.env" \
    "${HA_GENERATED}/redis.secret.env"
  rmdir "${LOW_GENERATED}" "${HA_GENERATED}" 2>/dev/null || true
  [[ -n "${WORK_DIR}" ]] || return
  rm -f -- "${WORK_DIR}"/*.yaml "${WORK_DIR}"/*.json "${WORK_DIR}/preexisting-generated.log"
  rmdir "${WORK_DIR}" 2>/dev/null || true
}

# Preconditions must run before an EXIT trap exists. A pre-existing generated
# directory belongs to an operator or CI job, never to this test.
command -v kubectl >/dev/null 2>&1 || fail "kubectl is required for offline Kustomize rendering."
command -v python3 >/dev/null 2>&1 || fail "python3 with PyYAML is required for rendered YAML assertions."
python3 -c 'import yaml' >/dev/null 2>&1 || \
  fail "PyYAML is required for rendered YAML assertions."
[[ ! -e "${LOW_GENERATED}" ]] || fail "Refusing to overwrite existing low-cost .generated input."
[[ ! -e "${HA_GENERATED}" ]] || fail "Refusing to overwrite existing ha .generated input."

# Every cleanup action below is now limited to test-owned fixtures.
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/runtime-kustomize-generator.XXXXXX")"
trap cleanup EXIT

# G-2.1 regression: the child sees an existing directory and must fail before
# it can register a cleanup trap. Its failure must preserve this sentinel.
mkdir -m 700 "${LOW_GENERATED}"
printf '%s\n' 'G2_1_TEST_OWNERSHIP_SENTINEL' > "${OWNERSHIP_SENTINEL}"
chmod 600 "${OWNERSHIP_SENTINEL}"
sentinel_hash_before="$(sha256sum "${OWNERSHIP_SENTINEL}" | awk '{print $1}')"
if "${SCRIPT_DIR}/test-generator.sh" > "${WORK_DIR}/preexisting-generated.log" 2>&1; then
  fail "Pre-existing generated ownership regression unexpectedly succeeded."
fi
[[ -d "${LOW_GENERATED}" ]] || fail "Child test removed the pre-existing generated directory."
[[ -f "${OWNERSHIP_SENTINEL}" ]] || fail "Child test removed the pre-existing sentinel."
[[ "${sentinel_hash_before}" == "$(sha256sum "${OWNERSHIP_SENTINEL}" | awk '{print $1}')" ]] || \
  fail "Child test modified the pre-existing sentinel."
rm -f -- "${OWNERSHIP_SENTINEL}"
rmdir "${LOW_GENERATED}"

mkdir -p "${LOW_GENERATED}" "${HA_GENERATED}"

write_inputs() {
  local config_value="$1"
  local backend_secret_value="$2"
  local redis_password="$3"
  local generated_dir

  for generated_dir in "${LOW_GENERATED}" "${HA_GENERATED}"; do
    printf '%s\n' \
      'SPRING_PROFILES_ACTIVE=prod' \
      "TEST_RUNTIME_CONFIG=${config_value}" \
      > "${generated_dir}/backend.config.env"
    printf '%s\n' \
      "JWT_SECRET=${backend_secret_value}" \
      'GOOGLE_CLIENT_SECRET=DUMMY_ONLY' \
      'APPKEY_ENC_KEY_V1=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=' \
      > "${generated_dir}/backend.secret.env"
    printf '%s\n' "password=${redis_password}" \
      > "${generated_dir}/redis.secret.env"
  done
}

render() {
  local overlay="$1"
  local output="$2"
  kubectl kustomize "${overlay}" > "${output}"
}

snapshot() {
  local rendered_yaml="$1"
  local expected_backend_replicas="$2"
  local expected_ha="$3"
  local output_json="$4"

  python3 - "${rendered_yaml}" "${expected_backend_replicas}" "${expected_ha}" "${output_json}" <<'PY'
import json
import sys
from pathlib import Path

import yaml

rendered_path, expected_replicas, expected_ha, output_path = sys.argv[1:]
documents = [document for document in yaml.safe_load_all(Path(rendered_path).read_text()) if document]


def one(kind, name):
    matches = [
        document
        for document in documents
        if document.get("kind") == kind and document.get("metadata", {}).get("name") == name
    ]
    if len(matches) != 1:
        raise AssertionError(f"Expected exactly one {kind}/{name}.")
    return matches[0]


def generated(kind, logical_name):
    prefix = logical_name + "-"
    matches = [
        document
        for document in documents
        if document.get("kind") == kind
        and document.get("metadata", {}).get("name", "").startswith(prefix)
    ]
    if len(matches) != 1:
        raise AssertionError(f"Expected exactly one generated {kind}/{logical_name}.")
    return matches[0]


backend_config = generated("ConfigMap", "saddallar-backend-config")
backend_secret = generated("Secret", "saddallar-backend-secret")
redis_secret = generated("Secret", "saddallar-redis-secret")
backend = one("Deployment", "backend")
redis = one("Deployment", "redis")

for resource in (backend_config, backend_secret, redis_secret, backend, redis):
    if resource["metadata"].get("namespace") != "saddallar":
        raise AssertionError("Runtime resource namespace changed unexpectedly.")

if backend["spec"]["replicas"] != int(expected_replicas):
    raise AssertionError("Backend replica count changed unexpectedly.")
if redis["spec"]["replicas"] != 1:
    raise AssertionError("Redis replica count changed unexpectedly.")
if redis["spec"].get("strategy", {}).get("type") != "Recreate":
    raise AssertionError("Redis deployment must use Recreate strategy.")
if backend["spec"]["template"]["spec"]["nodeSelector"] != {"saddallar-role": "app"}:
    raise AssertionError("Backend node selector changed unexpectedly.")
if redis["spec"]["template"]["spec"]["nodeSelector"] != {"saddallar-role": "app"}:
    raise AssertionError("Redis node selector changed unexpectedly.")
if expected_ha == "true" and not backend["spec"]["template"]["spec"].get("topologySpreadConstraints"):
    raise AssertionError("HA topology spread constraint is missing.")

backend_container = backend["spec"]["template"]["spec"]["containers"][0]
redis_container = redis["spec"]["template"]["spec"]["containers"][0]

if backend_container["image"] != "backend":
    raise AssertionError("Backend image handling changed unexpectedly.")
if redis_container["image"] != "redis:7.2.16-alpine":
    raise AssertionError("Redis image handling changed unexpectedly.")
if "readinessProbe" not in backend_container or "readinessProbe" not in redis_container:
    raise AssertionError("Existing readiness probes are missing.")

config_refs = [
    entry["configMapRef"]["name"]
    for entry in backend_container["envFrom"]
    if "configMapRef" in entry
]
backend_secret_refs = [
    entry["secretRef"]["name"]
    for entry in backend_container["envFrom"]
    if "secretRef" in entry
]
if len(config_refs) != 1 or len(backend_secret_refs) != 1:
    raise AssertionError("Backend envFrom ConfigMap/Secret references are incomplete.")
config_ref = config_refs[0]
backend_secret_ref = backend_secret_refs[0]
env_by_name = {entry["name"]: entry for entry in backend_container["env"]}
redis_env_by_name = {entry["name"]: entry for entry in redis_container["env"]}
redis_ref = env_by_name["SPRING_DATA_REDIS_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"]
redis_deployment_ref = redis_env_by_name["REDIS_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"]

if config_ref != backend_config["metadata"]["name"]:
    raise AssertionError("Backend ConfigMap reference was not hash-transformed.")
if backend_secret_ref != backend_secret["metadata"]["name"]:
    raise AssertionError("Backend Secret reference was not hash-transformed.")
if redis_ref != redis_secret["metadata"]["name"]:
    raise AssertionError("Backend Redis Secret reference was not hash-transformed.")
if redis_deployment_ref != redis_secret["metadata"]["name"]:
    raise AssertionError("Redis Secret reference was not hash-transformed.")
if redis_ref != redis_deployment_ref:
    raise AssertionError("Backend and Redis reference different Redis Secret generations.")
redis_component_label = "saddallar.io/runtime-component"
if redis_secret["metadata"].get("labels", {}).get(redis_component_label) != "redis":
    raise AssertionError("Generated Redis Secret is missing its runtime component label.")
if redis["metadata"].get("labels", {}).get(redis_component_label) != "redis":
    raise AssertionError("Redis Deployment is missing its runtime component label.")
if backend["metadata"].get("labels", {}).get(redis_component_label) == "redis":
    raise AssertionError("Backend Deployment must not have the Redis component label.")
if backend_config["metadata"].get("labels", {}).get(redis_component_label) == "redis":
    raise AssertionError("Backend ConfigMap must not have the Redis component label.")
if backend_secret["metadata"].get("labels", {}).get(redis_component_label) == "redis":
    raise AssertionError("Backend Secret must not have the Redis component label.")
redis_service = one("Service", "saddallar-redis")
if redis_service["metadata"].get("labels", {}).get(redis_component_label) != "redis":
    raise AssertionError("Redis Service is missing its runtime component label.")
if redis_service["spec"].get("selector") != {"app": "redis"}:
    raise AssertionError("Redis Service app selector changed unexpectedly.")
if env_by_name["SPRING_DATASOURCE_USERNAME"]["valueFrom"]["secretKeyRef"]["name"] != "saddallar-db-app":
    raise AssertionError("CloudNativePG DB username Secret ownership changed.")
if env_by_name["SPRING_DATASOURCE_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"] != "saddallar-db-app":
    raise AssertionError("CloudNativePG DB password Secret ownership changed.")
if env_by_name["OUTBOX_RELAY_INSTANCE_ID"]["valueFrom"]["fieldRef"]["fieldPath"] != "metadata.name":
    raise AssertionError("Outbox Relay identity reference changed.")

snapshot = {
    "backend_config": backend_config["metadata"]["name"],
    "backend_secret": backend_secret["metadata"]["name"],
    "redis_secret": redis_secret["metadata"]["name"],
    "backend_config_ref": config_ref,
    "backend_secret_ref": backend_secret_ref,
    "backend_redis_secret_ref": redis_ref,
    "redis_secret_ref": redis_deployment_ref,
}
Path(output_path).write_text(json.dumps(snapshot, sort_keys=True))
PY
}

assert_equal_snapshot() {
  local first="$1"
  local second="$2"
  cmp -s "${first}" "${second}" || fail "Identical generator inputs produced different resource names."
}

assert_same_generator_names() {
  local first="$1"
  local second="$2"

  python3 - "${first}" "${second}" <<'PY'
import json
import sys
from pathlib import Path

first = json.loads(Path(sys.argv[1]).read_text())
second = json.loads(Path(sys.argv[2]).read_text())
for key in ("backend_config", "backend_secret", "redis_secret"):
    if first[key] != second[key]:
        raise AssertionError(f"{key} hash differs for identical low-cost and HA inputs.")
PY
}

report_generated_names() {
  local snapshot_file="$1"

  python3 - "${snapshot_file}" <<'PY'
import json
import sys
from pathlib import Path

snapshot = json.loads(Path(sys.argv[1]).read_text())
print(f"Backend ConfigMap: {snapshot['backend_config']}")
print(f"Backend Secret: {snapshot['backend_secret']}")
print(f"Redis Secret: {snapshot['redis_secret']}")
PY
}

assert_selective_change() {
  local baseline="$1"
  local changed="$2"
  local changed_key="$3"

  python3 - "${baseline}" "${changed}" "${changed_key}" <<'PY'
import json
import sys
from pathlib import Path

baseline = json.loads(Path(sys.argv[1]).read_text())
changed = json.loads(Path(sys.argv[2]).read_text())
changed_key = sys.argv[3]
keys = ("backend_config", "backend_secret", "redis_secret")

for key in keys:
    if key == changed_key:
        if baseline[key] == changed[key]:
            raise AssertionError(f"{key} hash did not change.")
    elif baseline[key] != changed[key]:
        raise AssertionError(f"{key} hash changed unexpectedly.")

if changed["backend_config_ref"] != changed["backend_config"]:
    raise AssertionError("Backend ConfigMap reference does not match its current generation.")
if changed["backend_secret_ref"] != changed["backend_secret"]:
    raise AssertionError("Backend Secret reference does not match its current generation.")
if changed["backend_redis_secret_ref"] != changed["redis_secret"]:
    raise AssertionError("Backend Redis Secret reference does not match its current generation.")
if changed["redis_secret_ref"] != changed["redis_secret"]:
    raise AssertionError("Redis Secret reference does not match its current generation.")
PY
}

write_inputs "value-a" "THIS_IS_ONLY_A_DUMMY_BACKEND_SECRET_VALUE_A_1234567890" "dummy-redis-password-a"
render "${LOW_OVERLAY}" "${WORK_DIR}/low-a-1.yaml"
snapshot "${WORK_DIR}/low-a-1.yaml" 1 false "${WORK_DIR}/low-a-1.json"
render "${LOW_OVERLAY}" "${WORK_DIR}/low-a-2.yaml"
snapshot "${WORK_DIR}/low-a-2.yaml" 1 false "${WORK_DIR}/low-a-2.json"
assert_equal_snapshot "${WORK_DIR}/low-a-1.json" "${WORK_DIR}/low-a-2.json"

render "${HA_OVERLAY}" "${WORK_DIR}/ha-a.yaml"
snapshot "${WORK_DIR}/ha-a.yaml" 3 true "${WORK_DIR}/ha-a.json"
assert_same_generator_names "${WORK_DIR}/low-a-1.json" "${WORK_DIR}/ha-a.json"

write_inputs "value-b" "THIS_IS_ONLY_A_DUMMY_BACKEND_SECRET_VALUE_A_1234567890" "dummy-redis-password-a"
render "${LOW_OVERLAY}" "${WORK_DIR}/low-config-b.yaml"
snapshot "${WORK_DIR}/low-config-b.yaml" 1 false "${WORK_DIR}/low-config-b.json"
assert_selective_change "${WORK_DIR}/low-a-1.json" "${WORK_DIR}/low-config-b.json" "backend_config"

write_inputs "value-a" "THIS_IS_ONLY_A_DUMMY_BACKEND_SECRET_VALUE_A_1234567890" "dummy-redis-password-b"
render "${LOW_OVERLAY}" "${WORK_DIR}/low-redis-b.yaml"
snapshot "${WORK_DIR}/low-redis-b.yaml" 1 false "${WORK_DIR}/low-redis-b.json"
assert_selective_change "${WORK_DIR}/low-a-1.json" "${WORK_DIR}/low-redis-b.json" "redis_secret"

write_inputs "value-a" "THIS_IS_ONLY_A_DUMMY_BACKEND_SECRET_VALUE_B_1234567890" "dummy-redis-password-a"
render "${LOW_OVERLAY}" "${WORK_DIR}/low-backend-secret-b.yaml"
snapshot "${WORK_DIR}/low-backend-secret-b.yaml" 1 false "${WORK_DIR}/low-backend-secret-b.json"
assert_selective_change "${WORK_DIR}/low-a-1.json" "${WORK_DIR}/low-backend-secret-b.json" "backend_secret"

report_generated_names "${WORK_DIR}/low-a-1.json"
echo "Runtime Kustomize generator graph: PASS"
