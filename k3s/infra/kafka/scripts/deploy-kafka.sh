#!/usr/bin/env bash
set +xv
set -euo pipefail
umask 077

command -v kubectl >/dev/null 2>&1 || {
  echo "kubectl is required for Kafka deployment." >&2
  exit 1
}

KAFKA_NAMESPACE="kafka"
EXPECTED_SERVICE_ACCOUNT="system:serviceaccount:gitlab-cd:kafka-deployer"
SERVICE_ACCOUNT_DIR="/var/run/secrets/kubernetes.io/serviceaccount"
TOKEN_FILE="${SERVICE_ACCOUNT_DIR}/token"
CA_FILE="${SERVICE_ACCOUNT_DIR}/ca.crt"

[[ -r "$TOKEN_FILE" ]] || {
  echo "Mounted ServiceAccount token is missing or unreadable." >&2
  exit 1
}
[[ -r "$CA_FILE" ]] || {
  echo "Mounted ServiceAccount CA certificate is missing or unreadable." >&2
  exit 1
}
: "${KUBERNETES_SERVICE_HOST:?KUBERNETES_SERVICE_HOST is required}"
: "${KUBERNETES_SERVICE_PORT_HTTPS:?KUBERNETES_SERVICE_PORT_HTTPS is required}"
: "${CI_PROJECT_DIR:?CI_PROJECT_DIR is required}"

TEMP_DIR="$(mktemp -d)"
KUBECONFIG_FILE="${TEMP_DIR}/kubeconfig"
RENDERED_KAFKA="${TEMP_DIR}/kafka-workload.yaml"

cleanup_kafka_deploy() {
  local cleanup_status=0
  rm -f -- "$RENDERED_KAFKA" || cleanup_status=1
  rm -f -- "$KUBECONFIG_FILE" || cleanup_status=1
  rmdir -- "$TEMP_DIR" || cleanup_status=1
  if [[ "$cleanup_status" -ne 0 ]]; then
    echo "Kafka deploy temporary-file cleanup failed." >&2
  fi
  return "$cleanup_status"
}
trap cleanup_kafka_deploy EXIT INT TERM

cat > "$KUBECONFIG_FILE" <<EOF
apiVersion: v1
kind: Config
clusters:
  - name: infra
    cluster:
      certificate-authority: ${CA_FILE}
      server: https://${KUBERNETES_SERVICE_HOST}:${KUBERNETES_SERVICE_PORT_HTTPS}
users:
  - name: gitlab-cd-kafka-deployer
    user:
      tokenFile: ${TOKEN_FILE}
contexts:
  - name: infra
    context:
      cluster: infra
      namespace: ${KAFKA_NAMESPACE}
      user: gitlab-cd-kafka-deployer
current-context: infra
EOF
chmod 600 "$KUBECONFIG_FILE"
export KUBECONFIG="$KUBECONFIG_FILE"

# Fail closed unless the API server authenticates this Pod as the dedicated
# Kafka deploy ServiceAccount (not the runner's shared default identity).
current_service_account="$(kubectl auth whoami -o jsonpath='{.status.userInfo.username}')"
[[ "$current_service_account" == "$EXPECTED_SERVICE_ACCOUNT" ]] || {
  echo "Kafka deploy must run as ${EXPECTED_SERVICE_ACCOUNT}; got ${current_service_account:-<empty>}." >&2
  exit 1
}

can_i() {
  local verb="$1"
  local resource="$2"
  local result
  result="$(kubectl auth can-i "$verb" "$resource" -n "$KAFKA_NAMESPACE")"
  [[ "$result" == "yes" ]] || {
    echo "Kafka deploy ServiceAccount cannot $verb $resource in ${KAFKA_NAMESPACE}." >&2
    exit 1
  }
}

can_i create statefulsets.apps
can_i patch statefulsets.apps
can_i create services
can_i patch services
can_i get pods
can_i get persistentvolumeclaims

if [[ "$(kubectl auth can-i get secrets -n "$KAFKA_NAMESPACE")" != "no" ]]; then
  echo "Kafka deploy ServiceAccount must not read Secrets." >&2
  exit 1
fi

kubectl kustomize "${CI_PROJECT_DIR}/k3s/infra/kafka/workload" > "$RENDERED_KAFKA"

kind_count() {
  awk -v expected_kind="$1" \
    '$1 == "kind:" && $2 == expected_kind { count++ } END { print count + 0 }' \
    "$RENDERED_KAFKA"
}
[[ "$(kind_count Service)" -eq 4 ]] || {
  echo "Rendered Kafka workload must contain exactly four Services." >&2
  exit 1
}
[[ "$(kind_count StatefulSet)" -eq 3 ]] || {
  echo "Rendered Kafka workload must contain exactly three StatefulSets." >&2
  exit 1
}
if grep -Eq '^kind: (Namespace|Role|RoleBinding)$' "$RENDERED_KAFKA"; then
  echo "Rendered Kafka workload contains a bootstrap resource." >&2
  exit 1
fi

kubectl apply --dry-run=server -f "$RENDERED_KAFKA"
kubectl apply -f "$RENDERED_KAFKA"

for statefulset in kafka-1 kafka-2 kafka-3; do
  kubectl -n "$KAFKA_NAMESPACE" rollout status \
    "statefulset/${statefulset}" \
    --timeout=180s
  replicas="$(kubectl -n "$KAFKA_NAMESPACE" get statefulset "$statefulset" -o jsonpath='{.spec.replicas}')"
  ready_replicas="$(kubectl -n "$KAFKA_NAMESPACE" get statefulset "$statefulset" -o jsonpath='{.status.readyReplicas}')"
  [[ "$replicas" == "1" && "$ready_replicas" == "1" ]] || {
    echo "${statefulset} is not at 1/1 ready replicas." >&2
    exit 1
  }
done

ready_pods="$(kubectl -n "$KAFKA_NAMESPACE" get pods -l app=kafka \
  -o jsonpath='{range .items[*]}{.status.containerStatuses[0].ready}{"\n"}{end}' \
  | awk '$1 == "true" { count++ } END { print count + 0 }')"
[[ "$ready_pods" == "3" ]] || {
  echo "Kafka must have three Ready Pods." >&2
  exit 1
}

for service_and_port in \
  "kafka-1-external:31092" \
  "kafka-2-external:31093" \
  "kafka-3-external:31094"; do
  service="${service_and_port%%:*}"
  expected_port="${service_and_port##*:}"
  actual_port="$(kubectl -n "$KAFKA_NAMESPACE" get service "$service" \
    -o jsonpath='{.spec.ports[0].nodePort}')"
  [[ "$actual_port" == "$expected_port" ]] || {
    echo "Unexpected NodePort for ${service}." >&2
    exit 1
  }
done

pvc_statuses="$(kubectl -n "$KAFKA_NAMESPACE" get pvc -l app=kafka \
  -o jsonpath='{range .items[*]}{.status.phase}{"\n"}{end}')"
pvc_count="$(printf '%s\n' "$pvc_statuses" | awk 'NF { count++ } END { print count + 0 }')"
pvc_bound_count="$(printf '%s\n' "$pvc_statuses" | awk '$1 == "Bound" { count++ } END { print count + 0 }')"
[[ "$pvc_count" == "3" && "$pvc_bound_count" == "3" ]] || {
  echo "Kafka must have three Bound PVCs." >&2
  exit 1
}

echo "Kafka deployment and post-deploy verification passed."
