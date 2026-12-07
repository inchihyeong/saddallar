#!/usr/bin/env bash

# Deploys the Backend component from the complete runtime Kustomize graph.
# The caller chooses the image; this script is unaware of pipeline type.
set +xv
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
BACKEND_IMAGE="${BACKEND_IMAGE:-}"
KUBE_NAMESPACE="${KUBE_NAMESPACE:-}"
DEPLOY_PROFILE="${DEPLOY_PROFILE:-}"

fail() {
  echo "$1" >&2
  exit 1
}

ensure_redis_ready() {
  kubectl -n "${KUBE_NAMESPACE}" rollout status \
    deployment/redis \
    --timeout=30s
}

[[ -n "${BACKEND_IMAGE}" ]] || fail "BACKEND_IMAGE is required."
[[ -n "${KUBE_NAMESPACE}" ]] || fail "KUBE_NAMESPACE is required."

if [[ -z "${DEPLOY_PROFILE}" ]]; then
  DEPLOY_PROFILE="$(tr -d '\r\n' < "${REPO_ROOT}/k3s/ACTIVE_PROFILE")"
fi
case "${DEPLOY_PROFILE}" in
  low-cost|ha)
    ;;
  *)
    fail "Invalid deploy profile: ${DEPLOY_PROFILE}"
    ;;
esac

cd "${REPO_ROOT}"

KUSTOMIZATION_DIR="${REPO_ROOT}/k3s/runtime/overlays/${DEPLOY_PROFILE}"
KUSTOMIZATION_FILE="${KUSTOMIZATION_DIR}/kustomization.yaml"
[[ -f "${KUSTOMIZATION_FILE}" && ! -L "${KUSTOMIZATION_FILE}" ]] || \
  fail "Runtime kustomization file is missing or unsafe."

RENDERED_RUNTIME=""
KUSTOMIZATION_BACKUP=""
KUSTOMIZATION_BACKUP_READY=false
owns_generated_inputs=false

cleanup_backend_runtime() {
  local cleanup_status=0

  if [[ "${KUSTOMIZATION_BACKUP_READY}" == true ]]; then
    if cp -- "${KUSTOMIZATION_BACKUP}" "${KUSTOMIZATION_FILE}"; then
      KUSTOMIZATION_BACKUP_READY=false
    else
      cleanup_status=1
      echo "Runtime kustomization restore failed." >&2
    fi
  fi

  if [[ "${owns_generated_inputs}" == true ]]; then
    if "${SCRIPT_DIR}/cleanup-runtime-inputs.sh" "${DEPLOY_PROFILE}" >/dev/null; then
      owns_generated_inputs=false
    else
      cleanup_status=1
      echo "Generated runtime input cleanup failed." >&2
    fi
  fi

  if [[ -n "${RENDERED_RUNTIME}" ]]; then
    if rm -f -- "${RENDERED_RUNTIME}"; then
      RENDERED_RUNTIME=""
    else
      cleanup_status=1
      echo "Rendered runtime cleanup failed." >&2
    fi
  fi

  if [[ -n "${KUSTOMIZATION_BACKUP}" && "${KUSTOMIZATION_BACKUP_READY}" == false ]]; then
    if rm -f -- "${KUSTOMIZATION_BACKUP}"; then
      KUSTOMIZATION_BACKUP=""
    else
      cleanup_status=1
      echo "Runtime kustomization backup cleanup failed." >&2
    fi
  fi

  return "${cleanup_status}"
}

# The materializer owns partial-failure cleanup. This script takes ownership
# only after all three final files have been materialized successfully.
"${SCRIPT_DIR}/materialize-runtime-inputs.sh" "${DEPLOY_PROFILE}"
owns_generated_inputs=true
trap cleanup_backend_runtime EXIT INT TERM

KUSTOMIZATION_BACKUP="$(mktemp)"
cp -- "${KUSTOMIZATION_FILE}" "${KUSTOMIZATION_BACKUP}"
KUSTOMIZATION_BACKUP_READY=true

cd "${KUSTOMIZATION_DIR}"
kustomize edit set image "backend=${BACKEND_IMAGE}"
cd "${REPO_ROOT}"

RENDERED_RUNTIME="$(mktemp)"
kustomize build "${KUSTOMIZATION_DIR}" > "${RENDERED_RUNTIME}"

BACKEND_SELECTOR='saddallar.io/runtime-component=backend'
BACKEND_SELECTED_RESOURCES="$(kubectl apply \
  --dry-run=client \
  --validate=false \
  -f "${RENDERED_RUNTIME}" \
  -l "${BACKEND_SELECTOR}" \
  -o name)"

selected_count=0
selected_config_count=0
selected_secret_count=0
selected_deployment_count=0
selected_service_count=0
selected_service_monitor_count=0
selected_ingress_count=0
EXPECTED_BACKEND_CONFIG_NAME=""
EXPECTED_BACKEND_SECRET_NAME=""
while IFS= read -r resource; do
  [[ -n "${resource}" ]] || continue
  selected_count=$((selected_count + 1))
  case "${resource}" in
    configmap/saddallar-backend-config-*|configmap.v1/saddallar-backend-config-*)
      selected_config_count=$((selected_config_count + 1))
      EXPECTED_BACKEND_CONFIG_NAME="${resource#*/}"
      ;;
    secret/saddallar-backend-secret-*|secret.v1/saddallar-backend-secret-*)
      selected_secret_count=$((selected_secret_count + 1))
      EXPECTED_BACKEND_SECRET_NAME="${resource#*/}"
      ;;
    deployment.apps/backend|deployment/backend)
      selected_deployment_count=$((selected_deployment_count + 1))
      ;;
    service/backend-service|service.v1/backend-service)
      selected_service_count=$((selected_service_count + 1))
      ;;
    servicemonitor.monitoring.coreos.com/saddallar-backend|servicemonitor/saddallar-backend)
      selected_service_monitor_count=$((selected_service_monitor_count + 1))
      ;;
    ingress.networking.k8s.io/backend-ingress|ingress/backend-ingress)
      selected_ingress_count=$((selected_ingress_count + 1))
      ;;
    *)
      echo "Backend selector selected an unexpected resource: ${resource}" >&2
      exit 1
      ;;
  esac
done <<< "${BACKEND_SELECTED_RESOURCES}"

if [[ "${selected_count}" -ne 6 \
  || "${selected_config_count}" -ne 1 \
  || "${selected_secret_count}" -ne 1 \
  || "${selected_deployment_count}" -ne 1 \
  || "${selected_service_count}" -ne 1 \
  || "${selected_service_monitor_count}" -ne 1 \
  || "${selected_ingress_count}" -ne 1 ]]; then
  echo "Backend selector must select exactly the Backend-owned resource set." >&2
  exit 1
fi

REDIS_SELECTOR='saddallar.io/runtime-component=redis'
REDIS_SELECTED_RESOURCES="$(kubectl apply \
  --dry-run=client \
  --validate=false \
  -f "${RENDERED_RUNTIME}" \
  -l "${REDIS_SELECTOR}" \
  -o name)"

EXPECTED_REDIS_SECRET_NAME=""
redis_selected_count=0
redis_selected_secret_count=0
redis_selected_deployment_count=0
redis_selected_service_count=0
while IFS= read -r resource; do
  [[ -n "${resource}" ]] || continue
  redis_selected_count=$((redis_selected_count + 1))
  case "${resource}" in
    secret/saddallar-redis-secret-*|secret.v1/saddallar-redis-secret-*)
      redis_selected_secret_count=$((redis_selected_secret_count + 1))
      EXPECTED_REDIS_SECRET_NAME="${resource#*/}"
      ;;
    deployment.apps/redis|deployment/redis)
      redis_selected_deployment_count=$((redis_selected_deployment_count + 1))
      ;;
    service/saddallar-redis|service.v1/saddallar-redis)
      redis_selected_service_count=$((redis_selected_service_count + 1))
      ;;
    *)
      echo "Redis selector selected an unexpected resource." >&2
      exit 1
      ;;
  esac
done <<< "${REDIS_SELECTED_RESOURCES}"

if [[ "${redis_selected_count}" -ne 3 \
  || "${redis_selected_secret_count}" -ne 1 \
  || "${redis_selected_deployment_count}" -ne 1 \
  || "${redis_selected_service_count}" -ne 1 \
  || -z "${EXPECTED_REDIS_SECRET_NAME}" ]]; then
  echo "Redis selector did not expose the expected generated Secret." >&2
  exit 1
fi

CURRENT_REDIS_SECRET_NAME="$(kubectl -n "${KUBE_NAMESPACE}" get deployment redis \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="redis")].env[?(@.name=="REDIS_PASSWORD")].valueFrom.secretKeyRef.name}')"
case "${CURRENT_REDIS_SECRET_NAME}" in
  saddallar-redis-secret-*)
    ;;
  *)
    echo "Redis Deployment does not reference a hashed Redis Secret." >&2
    exit 1
    ;;
esac

if [[ "${EXPECTED_REDIS_SECRET_NAME}" != "${CURRENT_REDIS_SECRET_NAME}" ]]; then
  echo "Rendered Redis Secret generation differs from the live Redis generation." >&2
  exit 1
fi
kubectl -n "${KUBE_NAMESPACE}" get secret "${CURRENT_REDIS_SECRET_NAME}" -o name >/dev/null

# A deploy that cannot be verified is never started.
bash "${SCRIPT_DIR}/verify-app-rollout.sh" --preflight
# Backend deploy depends on Redis availability, not on a Redis re-apply.
ensure_redis_ready

kubectl apply \
  --validate=false \
  -f "${RENDERED_RUNTIME}" \
  -l "${BACKEND_SELECTOR}"

kubectl -n "${KUBE_NAMESPACE}" rollout status \
  deployment/backend \
  --timeout=180s

ACTUAL_IMAGE="$(kubectl -n "${KUBE_NAMESPACE}" get deployment backend \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="backend")].image}')"
if [[ "${ACTUAL_IMAGE}" != "${BACKEND_IMAGE}" ]]; then
  echo "Backend image verification failed." >&2
  exit 1
fi

ACTUAL_CONFIG_NAME="$(kubectl -n "${KUBE_NAMESPACE}" get deployment backend \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="backend")].envFrom[*].configMapRef.name}')"
ACTUAL_BACKEND_SECRET_NAME="$(kubectl -n "${KUBE_NAMESPACE}" get deployment backend \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="backend")].envFrom[*].secretRef.name}')"
ACTUAL_REDIS_SECRET_NAME="$(kubectl -n "${KUBE_NAMESPACE}" get deployment backend \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="backend")].env[?(@.name=="SPRING_DATA_REDIS_PASSWORD")].valueFrom.secretKeyRef.name}')"
ACTUAL_DB_USERNAME_SECRET_NAME="$(kubectl -n "${KUBE_NAMESPACE}" get deployment backend \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="backend")].env[?(@.name=="SPRING_DATASOURCE_USERNAME")].valueFrom.secretKeyRef.name}')"
ACTUAL_DB_PASSWORD_SECRET_NAME="$(kubectl -n "${KUBE_NAMESPACE}" get deployment backend \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="backend")].env[?(@.name=="SPRING_DATASOURCE_PASSWORD")].valueFrom.secretKeyRef.name}')"
OUTBOX_FIELD_PATH="$(kubectl -n "${KUBE_NAMESPACE}" get deployment backend \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="backend")].env[?(@.name=="OUTBOX_RELAY_INSTANCE_ID")].valueFrom.fieldRef.fieldPath}')"

if [[ "${ACTUAL_CONFIG_NAME}" != "${EXPECTED_BACKEND_CONFIG_NAME}" \
  || "${ACTUAL_BACKEND_SECRET_NAME}" != "${EXPECTED_BACKEND_SECRET_NAME}" ]]; then
  echo "Backend Deployment does not reference the generated Backend config resources." >&2
  exit 1
fi
case "${ACTUAL_CONFIG_NAME}" in
  saddallar-backend-config-*)
    ;;
  *)
    echo "Backend ConfigMap reference is not hashed." >&2
    exit 1
    ;;
esac
case "${ACTUAL_BACKEND_SECRET_NAME}" in
  saddallar-backend-secret-*)
    ;;
  *)
    echo "Backend Secret reference is not hashed." >&2
    exit 1
    ;;
esac
if [[ "${ACTUAL_REDIS_SECRET_NAME}" != "${CURRENT_REDIS_SECRET_NAME}" ]]; then
  echo "Backend and Redis use different Redis Secret generations." >&2
  exit 1
fi
if [[ "${ACTUAL_DB_USERNAME_SECRET_NAME}" != "saddallar-db-app" \
  || "${ACTUAL_DB_PASSWORD_SECRET_NAME}" != "saddallar-db-app" \
  || "${OUTBOX_FIELD_PATH}" != "metadata.name" ]]; then
  echo "Backend runtime Secret or Outbox identity contract changed." >&2
  exit 1
fi

kubectl -n "${KUBE_NAMESPACE}" get configmap "${ACTUAL_CONFIG_NAME}" -o name >/dev/null
kubectl -n "${KUBE_NAMESPACE}" get secret "${ACTUAL_BACKEND_SECRET_NAME}" -o name >/dev/null
kubectl -n "${KUBE_NAMESPACE}" get secret "${ACTUAL_REDIS_SECRET_NAME}" -o name >/dev/null

# Running Pods (not only the template) carry the image, never restarted, and
# answer readiness plus the DB/Redis dependency groups.
bash "${SCRIPT_DIR}/verify-app-rollout.sh" backend backend "${BACKEND_IMAGE}" management \
  /actuator/health/readiness /actuator/health/deploydb /actuator/health/deployredis

chmod +x "${SCRIPT_DIR}/prune-runtime-generations.sh"
"${SCRIPT_DIR}/prune-runtime-generations.sh" --apply
echo "Backend generator deployment verified: ${ACTUAL_IMAGE}"

cleanup_backend_runtime
trap - EXIT INT TERM
