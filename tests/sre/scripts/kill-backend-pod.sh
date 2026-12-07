#!/usr/bin/env bash
# Terminate Backend Pod(s) under load and record the routing timeline.
# Run on a host whose kube context is the app cluster (CP), from the repo root.
#
#   MODE=delete  bash tests/sre/scripts/kill-backend-pod.sh > d1-timeline.json   # graceful (grace 30s)
#   MODE=force   bash tests/sre/scripts/kill-backend-pod.sh > d2-timeline.json   # grace 1s (crash-like)
#   MODE=rollout bash tests/sre/scripts/kill-backend-pod.sh > d3-timeline.json   # rollout restart (a deploy)
#
# Every POLL_SECONDS it records changes of (a) the Pods ready in the Service's
# EndpointSlices, i.e. what Traefik routes to, and (b) Backend Pod states.
# It stops once all replicas are Ready endpoints again, no Pod is terminating,
# and SETTLE_SECONDS have passed. The JSON goes to stdout; progress to stderr.
set -euo pipefail

NS="${NS:-saddallar}"
MODE="${MODE:-delete}"
SERVICE="${SERVICE:-backend-service}"
SELECTOR="${SELECTOR:-app=backend}"
DEPLOYMENT="${DEPLOYMENT:-backend}"
TARGET="${TARGET:-}"
POLL_SECONDS="${POLL_SECONDS:-0.5}"
TIMEOUT="${TIMEOUT:-420}"
SETTLE_SECONDS="${SETTLE_SECONDS:-15}"

utc() { date -u +%Y-%m-%dT%H:%M:%S.%3NZ; }
log() { echo "[kill-backend-pod] $*" >&2; }

ready_endpoints() {
  kubectl -n "$NS" get endpointslices -l "kubernetes.io/service-name=${SERVICE}" \
    -o jsonpath='{range .items[*].endpoints[?(@.conditions.ready==true)]}{.targetRef.name}{"\n"}{end}' \
    2>/dev/null | sort -u | paste -sd, -
}

pod_states() {
  # name:ready[:terminating] sorted, e.g. backend-x:true,backend-y:false:terminating
  kubectl -n "$NS" get pods -l "$SELECTOR" \
    -o jsonpath='{range .items[*]}{.metadata.name}{":"}{.status.conditions[?(@.type=="Ready")].status}{":"}{.metadata.deletionTimestamp}{"\n"}{end}' \
    2>/dev/null | awk -F: '{r=tolower($2); if (r=="") r="false"; s=$1":"r; if ($3!="") s=s":terminating"; print s}' | sort | paste -sd, -
}

replicas="$(kubectl -n "$NS" get deploy "$DEPLOYMENT" -o jsonpath='{.spec.replicas}')"
initial_endpoints="$(ready_endpoints)"
initial_pods="$(pod_states)"
if [[ -z "$TARGET" && "$MODE" != "rollout" ]]; then
  TARGET="$(kubectl -n "$NS" get pods -l "$SELECTOR" -o jsonpath='{.items[0].metadata.name}')"
fi
target_node=""
[[ -n "$TARGET" ]] && target_node="$(kubectl -n "$NS" get pod "$TARGET" -o jsonpath='{.spec.nodeName}')"
log "mode=${MODE} target=${TARGET:-all} node=${target_node:-n/a} replicas=${replicas} endpoints=${initial_endpoints}"

action_utc="$(utc)"
case "$MODE" in
  delete)  kubectl -n "$NS" delete pod "$TARGET" --wait=false >/dev/null ;;
  force)   kubectl -n "$NS" delete pod "$TARGET" --grace-period=1 --wait=false >/dev/null ;;
  rollout) kubectl -n "$NS" rollout restart "deploy/${DEPLOYMENT}" >/dev/null ;;
  *) log "MODE must be delete, force or rollout"; exit 2 ;;
esac

events=()
last_eps="$initial_endpoints"
last_pods="$initial_pods"
done_since=""
deadline=$((SECONDS + TIMEOUT))
while (( SECONDS < deadline )); do
  now="$(utc)"
  eps="$(ready_endpoints)"
  pods="$(pod_states)"
  if [[ "$eps" != "$last_eps" ]]; then
    events+=("{\"utc\":\"$now\",\"type\":\"endpoints\",\"ready\":\"$eps\"}")
    log "$now endpoints: $eps"
    last_eps="$eps"
  fi
  if [[ "$pods" != "$last_pods" ]]; then
    events+=("{\"utc\":\"$now\",\"type\":\"pods\",\"state\":\"$pods\"}")
    log "$now pods: $pods"
    last_pods="$pods"
  fi
  ready_count="$(tr ',' '\n' <<<"$eps" | grep -c . || true)"
  # Replaced = the target (delete/force) or every initial Pod (rollout) is gone
  # from the ready endpoints.
  replaced="yes"
  if [[ "$MODE" == "rollout" ]]; then
    for old in ${initial_endpoints//,/ }; do
      [[ ",$eps," == *",$old,"* ]] && replaced="no"
    done
  elif [[ ",$eps," == *",$TARGET,"* ]]; then
    replaced="no"
  fi
  if [[ "$ready_count" -ge "$replicas" && "$replaced" == "yes" \
        && "$pods" != *terminating* && "$pods" != *":false"* ]]; then
    [[ -z "$done_since" ]] && done_since="$SECONDS"
    (( SECONDS - done_since >= SETTLE_SECONDS )) && break
  else
    done_since=""
  fi
  sleep "$POLL_SECONDS"
done
(( SECONDS < deadline )) || log "timeout after ${TIMEOUT}s; timeline may be incomplete"

joined=""
if (( ${#events[@]} )); then joined="$(IFS=,; echo "${events[*]}")"; fi
cat <<JSON
{"mode":"$MODE","action_utc":"$action_utc","target_pod":"$TARGET","target_node":"$target_node","replicas":$replicas,"initial_endpoints":"$initial_endpoints","initial_pods":"$initial_pods","events":[$joined],"end_utc":"$(utc)"}
JSON
