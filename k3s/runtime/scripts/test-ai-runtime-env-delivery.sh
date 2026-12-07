#!/usr/bin/env bash

# Offline regression for Agent/MCP ConfigMap and Secret generator delivery.
# It uses dummy File Variable paths only and refuses pre-existing inputs.
set +xv
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
WORK_DIR=""
declare -A owns_generated=()

fail() {
  echo "$1" >&2
  exit 1
}

generated_dir() {
  local service="$1"
  local profile="$2"
  printf '%s/k3s/%s/overlays/%s/.generated\n' "${REPO_ROOT}" "${service}" "${profile}"
}

cleanup() {
  local service profile key
  for service in agent-server mcp-server; do
    for profile in low-cost ha; do
      key="${service}:${profile}"
      if [[ "${owns_generated[${key}]:-false}" == true ]]; then
        bash "${SCRIPT_DIR}/cleanup-ai-runtime-inputs.sh" "${service}" "${profile}" >/dev/null || true
      fi
    done
  done
  if [[ -n "${WORK_DIR}" ]]; then
    rm -f -- "${WORK_DIR}/agent.secret.env" "${WORK_DIR}/mcp.secret.env" \
      "${WORK_DIR}/mcp.comments-only.secret.env" \
      "${WORK_DIR}/mcp.render-only.config.env" "${WORK_DIR}/empty.secret.env" \
      "${WORK_DIR}"/*.yaml "${WORK_DIR}"/*.log
    rmdir "${WORK_DIR}" 2>/dev/null || true
  fi
}

command -v kubectl >/dev/null 2>&1 || fail "kubectl is required."
command -v python3 >/dev/null 2>&1 || fail "python3 is required."
python3 -c 'import yaml' >/dev/null 2>&1 || fail "PyYAML is required."
for service in agent-server mcp-server; do
  for profile in low-cost ha; do
    [[ ! -e "$(generated_dir "${service}" "${profile}")" ]] || \
      fail "Refusing to overwrite pre-existing ${service}/${profile} generated inputs."
  done
done

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ai-runtime-inputs.XXXXXX")"
trap cleanup EXIT
printf '%s\n' 'GMS_API_KEY=AI_PRE_DEPLOY_TEST_AGENT_SECRET_9384' > "${WORK_DIR}/agent.secret.env"
printf '%s\n' \
  'DATABASE_URL=postgresql://AI_PRE_DEPLOY_TEST_MCP_SECRET_5721@db.invalid:5432/mcp' \
  'REDIS_URL=redis://:AI_PRE_DEPLOY_TEST_MCP_SECRET_5721@redis.invalid:6379/0' \
  'APPKEY_ENC_KEY_V1=AI_PRE_DEPLOY_TEST_MCP_SECRET_5721' \
  > "${WORK_DIR}/mcp.secret.env"
printf '%s\n' '# render-only fixture intentionally has no runtime secrets' \
  > "${WORK_DIR}/mcp.comments-only.secret.env"
sed 's/^MCP_MODE=live$/MCP_MODE=mock/' \
  "${REPO_ROOT}/k3s/mcp-server/env/prod.config.env" \
  > "${WORK_DIR}/mcp.render-only.config.env"
grep -Fqx 'MCP_MODE=mock' "${WORK_DIR}/mcp.render-only.config.env" || \
  fail "Unable to create the render-only MCP mock config fixture."
touch "${WORK_DIR}/empty.secret.env"
chmod 600 "${WORK_DIR}/agent.secret.env" "${WORK_DIR}/mcp.secret.env" \
  "${WORK_DIR}/mcp.comments-only.secret.env" \
  "${WORK_DIR}/mcp.render-only.config.env"

assert_render() {
  local service="$1"
  local profile="$2"
  local output="$3"
  local expected_replicas="$4"
  local expected_worker_replicas="${5:-0}"
  local expected_mcp_mode="${6:-live}"

  kubectl kustomize "${REPO_ROOT}/k3s/${service}/overlays/${profile}" > "${output}"
  python3 - "${output}" "${service}" "${expected_replicas}" \
    "${expected_worker_replicas}" "${expected_mcp_mode}" <<'PY'
import sys
from pathlib import Path

import yaml

path, service, expected_replicas, expected_worker_replicas, expected_mcp_mode = sys.argv[1:]
documents = [item for item in yaml.safe_load_all(Path(path).read_text()) if item]
expected = {
    "agent-server": ("saddallar-agent-config", "saddallar-agent-secret", "agent-server"),
    "mcp-server": ("saddallar-mcp-config", "saddallar-mcp-secret", "mcp-server"),
}[service]
config_logical, secret_logical, deployment_name = expected

if {item["kind"] for item in documents} != {"ConfigMap", "Secret", "Deployment", "Service"}:
    raise AssertionError("Unexpected AI runtime resource set.")
if any(item.get("kind") == "Ingress" for item in documents):
    raise AssertionError("AI runtime must not create an Ingress.")

def one(kind, predicate):
    matches = [item for item in documents if item.get("kind") == kind and predicate(item)]
    if len(matches) != 1:
        raise AssertionError(f"Expected exactly one matching {kind}.")
    return matches[0]

config = one("ConfigMap", lambda item: item["metadata"]["name"].startswith(config_logical + "-"))
secret = one("Secret", lambda item: item["metadata"]["name"].startswith(secret_logical + "-"))
deployment = one("Deployment", lambda item: item["metadata"]["name"] == deployment_name)
service_doc = one("Service", lambda item: item["metadata"]["name"] == deployment_name)
deployments = [item for item in documents if item.get("kind") == "Deployment"]
expected_deployment_names = {
    "agent-server": {"agent-server", "agent-worker"},
    "mcp-server": {"mcp-server"},
}[service]
if len(deployments) != len(expected_deployment_names) or {
    item["metadata"]["name"] for item in deployments
} != expected_deployment_names:
    raise AssertionError("AI Deployment set drifted.")
services = [item for item in documents if item.get("kind") == "Service"]
if len(services) != 1 or services[0]["metadata"]["name"] != deployment_name:
    raise AssertionError("AI runtime must expose only its API Deployment Service.")
if any(item["metadata"].get("namespace") != "saddallar" for item in documents):
    raise AssertionError("AI runtime namespace drifted.")
if deployment["spec"]["replicas"] != int(expected_replicas):
    raise AssertionError("Replica contract drifted.")
if service_doc["spec"].get("type") != "ClusterIP":
    raise AssertionError("AI Service must remain ClusterIP.")
if service_doc["spec"].get("selector") != {"app": deployment_name}:
    raise AssertionError("AI Service selector drifted.")

def container_for(item):
    containers = item["spec"]["template"]["spec"]["containers"]
    if len(containers) != 1:
        raise AssertionError("AI Deployment container set drifted.")
    return containers[0]

def generated_refs(container):
    config_refs = [
        entry["configMapRef"]["name"]
        for entry in container["envFrom"]
        if "configMapRef" in entry
    ]
    secret_refs = [
        entry["secretRef"]["name"]
        for entry in container["envFrom"]
        if "secretRef" in entry
    ]
    expected_refs = ([config["metadata"]["name"]], [secret["metadata"]["name"]])
    if (config_refs, secret_refs) != expected_refs:
        raise AssertionError("Deployment envFrom did not receive generated hashed references.")
    return config_refs[0], secret_refs[0]

container = container_for(deployment)
primary_refs = generated_refs(container)
if service == "agent-server":
    mcp_url = config.get("data", {}).get("MCP_SERVER_URL")
    if mcp_url != "http://mcp-server:8000/mcp" or "127.0.0.1" in mcp_url or "localhost" in mcp_url:
        raise AssertionError("Agent MCP endpoint is not the internal Service DNS endpoint.")
    required_worker_config = {
        "KAFKA_BOOTSTRAP_SERVERS",
        "KAFKA_REQUEST_TOPIC",
        "KAFKA_EVENTS_TOPIC",
        "KAFKA_CONSUMER_GROUP",
        "KAFKA_MAX_POLL_RECORDS",
        "WORKER_ENV",
        "WORKER_HEALTH_PORT",
    }
    if not required_worker_config.issubset(config.get("data", {})):
        raise AssertionError("Agent worker configuration is incomplete.")
    worker = one("Deployment", lambda item: item["metadata"]["name"] == "agent-worker")
    if worker["spec"]["replicas"] != int(expected_worker_replicas):
        raise AssertionError("Agent worker replica contract drifted.")
    worker_container = container_for(worker)
    if generated_refs(worker_container) != primary_refs:
        raise AssertionError("Agent API and worker generations differ.")
    if worker_container.get("image") != container.get("image"):
        raise AssertionError("Agent API and worker images differ.")
    if worker_container.get("command") != ["/opt/venv/bin/python", "-m", "app.worker"]:
        raise AssertionError("Agent worker command drifted.")
    if worker_container.get("ports") != [{"containerPort": 8002, "name": "health"}]:
        raise AssertionError("Agent worker health port drifted.")
    for probe_name in ("startupProbe", "readinessProbe", "livenessProbe"):
        http_get = worker_container.get(probe_name, {}).get("httpGet")
        if http_get != {"path": "/health", "port": "health"}:
            raise AssertionError(f"Agent worker {probe_name} drifted.")
if service == "mcp-server":
    expected_mcp_policy = {
        "MCP_MODE": expected_mcp_mode,
        "TRADING_ENABLED": "false",
        "DEV_MODE": "false",
    }
    actual_mcp_policy = {
        key: config.get("data", {}).get(key)
        for key in expected_mcp_policy
    }
    if actual_mcp_policy != expected_mcp_policy:
        raise AssertionError(
            f"MCP production policy drifted: {actual_mcp_policy!r}"
        )
PY
}

materialize_and_check() {
  local service="$1"
  local profile="$2"
  local variable_name="$3"
  local source="$4"
  local expected_replicas="$5"
  local expected_worker_replicas="${6:-0}"
  local key="${service}:${profile}"
  local config_source="${REPO_ROOT}/k3s/${service}/env/prod.config.env"
  local before after log_file="${WORK_DIR}/${service}-${profile}.log"

  before="$(sha256sum "${config_source}" | awk '{print $1}')"
  if ! env "${variable_name}=${source}" bash "${SCRIPT_DIR}/materialize-ai-runtime-inputs.sh" "${service}" "${profile}" >"${log_file}" 2>&1; then
    fail "${service}/${profile} materialization failed."
  fi
  owns_generated["${key}"]=true
  after="$(sha256sum "${config_source}" | awk '{print $1}')"
  [[ "${before}" == "${after}" ]] || fail "Materialization mutated its config source."
  [[ -d "$(generated_dir "${service}" "${profile}")" ]] || fail "Generated directory is missing."
  for input in prod.config.env prod.secret.env; do
    path="$(generated_dir "${service}" "${profile}")/${input}"
    [[ -f "${path}" && ! -L "${path}" && -s "${path}" ]] || fail "Generated input verification failed."
    [[ "$(stat -c '%a' "${path}")" == 600 ]] || fail "Generated input mode must be 600."
  done
  [[ "$(stat -c '%a' "$(generated_dir "${service}" "${profile}")")" == 700 ]] || fail "Generated directory mode must be 700."
  grep -Fq 'AI_PRE_DEPLOY_TEST_' "${log_file}" && fail "Secret marker leaked to materializer output."
  [[ ! -e "$(generated_dir "${service}" ha)" || "${profile}" == ha ]] || fail "Profile isolation failed."
  assert_render "${service}" "${profile}" "${WORK_DIR}/${service}-${profile}.yaml" \
    "${expected_replicas}" "${expected_worker_replicas}"
  if env "${variable_name}=${source}" bash "${SCRIPT_DIR}/materialize-ai-runtime-inputs.sh" "${service}" "${profile}" >/dev/null 2>&1; then
    fail "Materializer overwrote existing generated inputs."
  fi
  bash "${SCRIPT_DIR}/cleanup-ai-runtime-inputs.sh" "${service}" "${profile}"
  owns_generated["${key}"]=false
  [[ ! -e "$(generated_dir "${service}" "${profile}")" ]] || fail "Generated input cleanup failed."
  bash "${SCRIPT_DIR}/cleanup-ai-runtime-inputs.sh" "${service}" "${profile}"
}

materialize_comments_only_mcp() {
  local profile="low-cost"
  local key="mcp-server:${profile}"
  local source="${WORK_DIR}/mcp.comments-only.secret.env"
  local config="${WORK_DIR}/mcp.render-only.config.env"
  local generated="$(generated_dir mcp-server "${profile}")"
  local log_file="${WORK_DIR}/mcp-comments-only.log"
  local rendered="${WORK_DIR}/mcp-comments-only.yaml"

  if ! AI_RUNTIME_CONFIG_ENV_FILE="${config}" MCP_PROD_SECRET_ENV="${source}" \
    bash "${SCRIPT_DIR}/materialize-ai-runtime-inputs.sh" mcp-server "${profile}" >"${log_file}" 2>&1; then
    fail "Comments-only MCP secret materialization failed."
  fi
  owns_generated["${key}"]=true
  [[ -f "${generated}/prod.secret.env" && ! -L "${generated}/prod.secret.env" && -s "${generated}/prod.secret.env" ]] || \
    fail "Comments-only MCP generated secret input is missing."
  cmp -s "${source}" "${generated}/prod.secret.env" || \
    fail "Comments-only MCP secret input was not byte-preserved."
  grep -Fq '# render-only fixture intentionally has no runtime secrets' "${log_file}" && \
    fail "Comments-only MCP secret content leaked to materializer output."

  assert_render mcp-server "${profile}" "${rendered}" 1 0 mock
  python3 - "${rendered}" <<'PY'
import sys
from pathlib import Path

import yaml

documents = [item for item in yaml.safe_load_all(Path(sys.argv[1]).read_text()) if item]
secrets = [
    item for item in documents
    if item.get("kind") == "Secret"
    and item.get("metadata", {}).get("name", "").startswith("saddallar-mcp-secret-")
]
if len(secrets) != 1:
    raise AssertionError("Expected exactly one hashed MCP Secret.")
if secrets[0].get("data"):
    raise AssertionError("Comments-only MCP secret must not synthesize Secret data.")
PY

  bash "${SCRIPT_DIR}/cleanup-ai-runtime-inputs.sh" mcp-server "${profile}"
  owns_generated["${key}"]=false
  [[ ! -e "${generated}" ]] || fail "Comments-only MCP generated input cleanup failed."
}

if env -u AGENT_PROD_SECRET_ENV bash "${SCRIPT_DIR}/materialize-ai-runtime-inputs.sh" agent-server low-cost >/dev/null 2>&1; then
  fail "Missing AGENT_PROD_SECRET_ENV unexpectedly succeeded."
fi
if env -u MCP_PROD_SECRET_ENV bash "${SCRIPT_DIR}/materialize-ai-runtime-inputs.sh" mcp-server low-cost >/dev/null 2>&1; then
  fail "Missing MCP_PROD_SECRET_ENV unexpectedly succeeded."
fi
if AGENT_PROD_SECRET_ENV="${WORK_DIR}/does-not-exist" \
  bash "${SCRIPT_DIR}/materialize-ai-runtime-inputs.sh" agent-server low-cost >/dev/null 2>&1; then
  fail "Nonexistent AGENT_PROD_SECRET_ENV path unexpectedly succeeded."
fi
if MCP_PROD_SECRET_ENV="${WORK_DIR}/empty.secret.env" \
  bash "${SCRIPT_DIR}/materialize-ai-runtime-inputs.sh" mcp-server low-cost >/dev/null 2>&1; then
  fail "Empty MCP_PROD_SECRET_ENV path unexpectedly succeeded."
fi

materialize_and_check agent-server low-cost AGENT_PROD_SECRET_ENV "${WORK_DIR}/agent.secret.env" 1 1
materialize_and_check agent-server ha AGENT_PROD_SECRET_ENV "${WORK_DIR}/agent.secret.env" 3 3
materialize_and_check mcp-server low-cost MCP_PROD_SECRET_ENV "${WORK_DIR}/mcp.secret.env" 1
materialize_comments_only_mcp
materialize_and_check mcp-server ha MCP_PROD_SECRET_ENV "${WORK_DIR}/mcp.secret.env" 3

echo "AI runtime environment delivery test: PASS"
