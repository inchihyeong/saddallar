#!/usr/bin/env bash

# Deploys one AI service with generated ConfigMap and Secret inputs. The caller
# chooses the image; this script is independent of the GitLab pipeline type.
set +xv
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
SERVICE="${1:-}"
SERVICE_IMAGE="${SERVICE_IMAGE:-}"
KUBE_NAMESPACE="${KUBE_NAMESPACE:-}"
DEPLOY_PROFILE="${DEPLOY_PROFILE:-}"

fail() {
  echo "$1" >&2
  exit 1
}

case "${SERVICE}" in
  agent-server)
    CONFIG_LOGICAL_NAME="saddallar-agent-config"
    SECRET_LOGICAL_NAME="saddallar-agent-secret"
    DEPLOYMENT_NAMES=("agent-server" "agent-worker")
    # Container port name serving /health, per Deployment.
    HEALTH_PORTS=("http" "health")
    SERVICE_NAME="agent-server"
    ;;
  mcp-server)
    CONFIG_LOGICAL_NAME="saddallar-mcp-config"
    SECRET_LOGICAL_NAME="saddallar-mcp-secret"
    DEPLOYMENT_NAMES=("mcp-server")
    HEALTH_PORTS=("http")
    SERVICE_NAME="mcp-server"
    ;;
  *)
    fail "Unsupported AI runtime service."
    ;;
esac

[[ -n "${SERVICE_IMAGE}" ]] || fail "SERVICE_IMAGE is required."
[[ -n "${KUBE_NAMESPACE}" ]] || fail "KUBE_NAMESPACE is required."
if [[ -z "${DEPLOY_PROFILE}" ]]; then
  DEPLOY_PROFILE="$(tr -d '\r\n' < "${REPO_ROOT}/k3s/ACTIVE_PROFILE")"
fi
case "${DEPLOY_PROFILE}" in
  low-cost|ha)
    ;;
  *)
    fail "Invalid deploy profile."
    ;;
esac

KUSTOMIZATION_DIR="${REPO_ROOT}/k3s/${SERVICE}/overlays/${DEPLOY_PROFILE}"
KUSTOMIZATION_FILE="${KUSTOMIZATION_DIR}/kustomization.yaml"
[[ -f "${KUSTOMIZATION_FILE}" && ! -L "${KUSTOMIZATION_FILE}" ]] || \
  fail "AI runtime kustomization file is missing or unsafe."

RENDERED_RUNTIME=""
KUSTOMIZATION_BACKUP=""
KUSTOMIZATION_BACKUP_READY=false
owns_generated_inputs=false

cleanup_ai_runtime() {
  local cleanup_status=0

  if [[ "${KUSTOMIZATION_BACKUP_READY}" == true ]]; then
    if cp -- "${KUSTOMIZATION_BACKUP}" "${KUSTOMIZATION_FILE}"; then
      KUSTOMIZATION_BACKUP_READY=false
    else
      cleanup_status=1
      echo "AI runtime kustomization restore failed." >&2
    fi
  fi
  if [[ "${owns_generated_inputs}" == true ]]; then
    if bash "${SCRIPT_DIR}/cleanup-ai-runtime-inputs.sh" "${SERVICE}" "${DEPLOY_PROFILE}" >/dev/null; then
      owns_generated_inputs=false
    else
      cleanup_status=1
      echo "Generated AI runtime input cleanup failed." >&2
    fi
  fi
  if [[ -n "${RENDERED_RUNTIME}" ]]; then
    if rm -f -- "${RENDERED_RUNTIME}"; then
      RENDERED_RUNTIME=""
    else
      cleanup_status=1
      echo "Rendered AI runtime cleanup failed." >&2
    fi
  fi
  if [[ -n "${KUSTOMIZATION_BACKUP}" && "${KUSTOMIZATION_BACKUP_READY}" == false ]]; then
    if rm -f -- "${KUSTOMIZATION_BACKUP}"; then
      KUSTOMIZATION_BACKUP=""
    else
      cleanup_status=1
      echo "AI runtime kustomization backup cleanup failed." >&2
    fi
  fi
  return "${cleanup_status}"
}

cd "${REPO_ROOT}"
bash "${SCRIPT_DIR}/materialize-ai-runtime-inputs.sh" "${SERVICE}" "${DEPLOY_PROFILE}"
owns_generated_inputs=true
trap cleanup_ai_runtime EXIT INT TERM

KUSTOMIZATION_BACKUP="$(mktemp)"
chmod 600 "${KUSTOMIZATION_BACKUP}"
cp -- "${KUSTOMIZATION_FILE}" "${KUSTOMIZATION_BACKUP}"
KUSTOMIZATION_BACKUP_READY=true

cd "${KUSTOMIZATION_DIR}"
kustomize edit set image "${SERVICE}=${SERVICE_IMAGE}"
cd "${REPO_ROOT}"

RENDERED_RUNTIME="$(mktemp)"
chmod 600 "${RENDERED_RUNTIME}"
kustomize build "${KUSTOMIZATION_DIR}" > "${RENDERED_RUNTIME}"

SELECTED_RESOURCES="$(kubectl apply --dry-run=client --validate=false -f "${RENDERED_RUNTIME}" -o name)"
selected_count=0
config_count=0
secret_count=0
deployment_count=0
service_count=0
declare -A selected_deployments=()
EXPECTED_CONFIG_NAME=""
EXPECTED_SECRET_NAME=""
while IFS= read -r resource; do
  [[ -n "${resource}" ]] || continue
  selected_count=$((selected_count + 1))
  case "${resource}" in
    configmap/${CONFIG_LOGICAL_NAME}-*|configmap.v1/${CONFIG_LOGICAL_NAME}-*)
      config_count=$((config_count + 1))
      EXPECTED_CONFIG_NAME="${resource#*/}"
      ;;
    secret/${SECRET_LOGICAL_NAME}-*|secret.v1/${SECRET_LOGICAL_NAME}-*)
      secret_count=$((secret_count + 1))
      EXPECTED_SECRET_NAME="${resource#*/}"
      ;;
    deployment.apps/*|deployment/*)
      rendered_deployment="${resource#*/}"
      deployment_expected=false
      for deployment_name in "${DEPLOYMENT_NAMES[@]}"; do
        if [[ "${rendered_deployment}" == "${deployment_name}" ]]; then
          deployment_expected=true
          break
        fi
      done
      [[ "${deployment_expected}" == true ]] || fail "AI runtime render selected an unexpected Deployment."
      [[ -z "${selected_deployments[${rendered_deployment}]:-}" ]] || \
        fail "AI runtime render selected a duplicate Deployment."
      selected_deployments["${rendered_deployment}"]=true
      deployment_count=$((deployment_count + 1))
      ;;
    service/${SERVICE_NAME}|service.v1/${SERVICE_NAME})
      service_count=$((service_count + 1))
      ;;
    *)
      echo "AI runtime render selected an unexpected resource." >&2
      exit 1
      ;;
  esac
done <<< "${SELECTED_RESOURCES}"

expected_deployment_count="${#DEPLOYMENT_NAMES[@]}"
expected_selected_count=$((expected_deployment_count + 3))
if [[ "${selected_count}" -ne "${expected_selected_count}" || "${config_count}" -ne 1 \
  || "${secret_count}" -ne 1 || "${deployment_count}" -ne "${expected_deployment_count}" \
  || "${service_count}" -ne 1 ]]; then
  echo "AI runtime render contains an unexpected resource count." >&2
  exit 1
fi
for deployment_name in "${DEPLOYMENT_NAMES[@]}"; do
  [[ "${selected_deployments[${deployment_name}]:-false}" == true ]] || \
    fail "AI runtime render is missing an expected Deployment."
done

# A deploy that cannot be verified is never started.
bash "${SCRIPT_DIR}/verify-app-rollout.sh" --preflight
kubectl apply --validate=false -f "${RENDERED_RUNTIME}"
for index in "${!DEPLOYMENT_NAMES[@]}"; do
  deployment_name="${DEPLOYMENT_NAMES[${index}]}"
  kubectl -n "${KUBE_NAMESPACE}" rollout status "deployment/${deployment_name}" --timeout=180s

  ACTUAL_IMAGE="$(kubectl -n "${KUBE_NAMESPACE}" get deployment "${deployment_name}" \
    -o "jsonpath={.spec.template.spec.containers[?(@.name==\"${deployment_name}\")].image}")"
  [[ "${ACTUAL_IMAGE}" == "${SERVICE_IMAGE}" ]] || fail "AI service image verification failed."
  ACTUAL_CONFIG_NAME="$(kubectl -n "${KUBE_NAMESPACE}" get deployment "${deployment_name}" \
    -o 'jsonpath={.spec.template.spec.containers[?(@.name=="'"${deployment_name}"'")].envFrom[*].configMapRef.name}')"
  ACTUAL_SECRET_NAME="$(kubectl -n "${KUBE_NAMESPACE}" get deployment "${deployment_name}" \
    -o 'jsonpath={.spec.template.spec.containers[?(@.name=="'"${deployment_name}"'")].envFrom[*].secretRef.name}')"

  [[ "${ACTUAL_CONFIG_NAME}" == "${EXPECTED_CONFIG_NAME}" \
    && "${ACTUAL_SECRET_NAME}" == "${EXPECTED_SECRET_NAME}" ]] || \
    fail "AI Deployment does not reference the rendered generated configuration resources."
  case "${ACTUAL_CONFIG_NAME}" in "${CONFIG_LOGICAL_NAME}"-*) ;; *) fail "AI ConfigMap reference is not hashed." ;; esac
  case "${ACTUAL_SECRET_NAME}" in "${SECRET_LOGICAL_NAME}"-*) ;; *) fail "AI Secret reference is not hashed." ;; esac
  # Running Pods carry the image, never restarted, and answer /health.
  bash "${SCRIPT_DIR}/verify-app-rollout.sh" "${deployment_name}" "${deployment_name}" "${SERVICE_IMAGE}" \
    "${HEALTH_PORTS[${index}]}" /health
done
kubectl -n "${KUBE_NAMESPACE}" get configmap "${ACTUAL_CONFIG_NAME}" -o name >/dev/null
kubectl -n "${KUBE_NAMESPACE}" get secret "${ACTUAL_SECRET_NAME}" -o name >/dev/null

echo "AI generator deployment verified: ${DEPLOYMENT_NAMES[*]}"
cleanup_ai_runtime
trap - EXIT INT TERM
