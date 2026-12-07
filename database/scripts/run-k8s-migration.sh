#!/bin/sh
set -eu

for name in CI_PIPELINE_ID CI_JOB_ID CI_COMMIT_SHA ECR_REGISTRY ECR_REPOSITORY KUBE_CONTEXT KUBE_NAMESPACE; do
    eval "value=\${$name:-}"
    if [ -z "$value" ]; then
        echo "$name must be set." >&2
        exit 1
    fi
done

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
project_dir=$(CDPATH= cd -- "$script_dir/../.." && pwd)
template="$project_dir/k3s/database/flyway/flyway-job.yaml"
job_name="flyway-${CI_PIPELINE_ID}-${CI_JOB_ID}"
flyway_image="${ECR_REGISTRY}/${ECR_REPOSITORY}:${CI_COMMIT_SHA}"
timeout_seconds="${FLYWAY_JOB_TIMEOUT_SECONDS:-240}"
rendered_manifest=$(mktemp)

cleanup() {
    rm -f "$rendered_manifest"
}
trap cleanup EXIT HUP INT TERM

print_logs() {
    echo "=== flyway-migrate logs ==="
    kubectl --context "$KUBE_CONTEXT" -n "$KUBE_NAMESPACE" \
        logs "job/$job_name" -c flyway-migrate || true

    echo "=== flyway-validate logs ==="
    kubectl --context "$KUBE_CONTEXT" -n "$KUBE_NAMESPACE" \
        logs "job/$job_name" -c flyway-validate || true
}

print_failure_details() {
    pod_name=$( \
        kubectl --context "$KUBE_CONTEXT" -n "$KUBE_NAMESPACE" \
            get pods -l "job-name=$job_name" \
            -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || true
    )

    echo "=== Job description ==="
    kubectl --context "$KUBE_CONTEXT" -n "$KUBE_NAMESPACE" describe job "$job_name" || true

    if [ -n "$pod_name" ]; then
        echo "=== Pod description ==="
        kubectl --context "$KUBE_CONTEXT" -n "$KUBE_NAMESPACE" describe pod "$pod_name" || true
    fi
}

if [ ! -f "$template" ]; then
    echo "Flyway Job manifest was not found: $template" >&2
    exit 1
fi

kubectl --context "$KUBE_CONTEXT" -n "$KUBE_NAMESPACE" get service saddallar-db-rw >/dev/null
kubectl --context "$KUBE_CONTEXT" -n "$KUBE_NAMESPACE" get secret saddallar-db-app >/dev/null

sed \
    -e "s|__JOB_NAME__|$job_name|g" \
    -e "s|__NAMESPACE__|$KUBE_NAMESPACE|g" \
    -e "s|__FLYWAY_IMAGE__|$flyway_image|g" \
    "$template" > "$rendered_manifest"

kubectl --context "$KUBE_CONTEXT" -n "$KUBE_NAMESPACE" apply -f "$rendered_manifest"

deadline=$(( $(date +%s) + timeout_seconds ))

while :; do
    succeeded=$(kubectl --context "$KUBE_CONTEXT" -n "$KUBE_NAMESPACE" \
        get job "$job_name" -o jsonpath='{.status.succeeded}')
    failed=$(kubectl --context "$KUBE_CONTEXT" -n "$KUBE_NAMESPACE" \
        get job "$job_name" -o jsonpath='{.status.failed}')

    if [ "${succeeded:-0}" -ge 1 ]; then
        print_logs
        echo "Flyway migration Job completed successfully."
        exit 0
    fi

    if [ "${failed:-0}" -ge 1 ]; then
        print_logs
        print_failure_details
        echo "Flyway migration Job failed." >&2
        exit 1
    fi

    if [ "$(date +%s)" -ge "$deadline" ]; then
        print_logs
        print_failure_details
        echo "Timed out waiting for Flyway migration Job after ${timeout_seconds}s." >&2
        exit 1
    fi

    sleep 2
done
