#!/usr/bin/env bash
# Kill the agent-worker Pod that owns one ai.chat.request partition and record
# the failover timeline. Run on a host whose kube context is the app cluster (CP).
#
#   PARTITION=0 GRACE=1 bash tests/sre/scripts/kill-agent-worker.sh > timeline.json
#
# GRACE=1: SIGTERM then SIGKILL after 1 s. With LLM_MOCK_DELAY_MS>=1000 a job is
# still in flight, so its offset is never committed and the consumer never sends
# LeaveGroup (crash-like). The worker is PID 1, so an in-container `kill -9 1`
# would be ignored; deleting the Pod is the reliable way to kill it.
# GRACE=30 reproduces a graceful rollout-style shutdown for comparison.
set -euo pipefail

NS="${NS:-saddallar}"
PARTITION="${PARTITION:-0}"
GRACE="${GRACE:-1}"
READY_TIMEOUT="${READY_TIMEOUT:-240}"
SETTLE_SECONDS="${SETTLE_SECONDS:-30}"

utc() { date -u +%Y-%m-%dT%H:%M:%S.%3NZ; }
log() { echo "[kill-agent-worker] $*" >&2; }

owner=""
for pod in $(kubectl -n "$NS" get pods -l app=agent-worker -o jsonpath='{.items[*].metadata.name}'); do
  line="$(kubectl -n "$NS" logs "$pod" --tail=-1 2>/dev/null | grep "Setting newly assigned partitions" | tail -1 || true)"
  if grep -q "partition=${PARTITION})" <<<"$line"; then
    owner="$pod"
  fi
done
[[ -n "$owner" ]] || { log "no agent-worker currently owns partition ${PARTITION}"; exit 1; }
node="$(kubectl -n "$NS" get pod "$owner" -o jsonpath='{.spec.nodeName}')"
before="$(kubectl -n "$NS" get pods -l app=agent-worker -o jsonpath='{.items[*].metadata.name}')"
log "partition ${PARTITION} owner: ${owner} on ${node}; deleting with grace ${GRACE}s"

kill_utc="$(utc)"
kubectl -n "$NS" delete pod "$owner" --grace-period="$GRACE" --wait=false >/dev/null

replacement=""
ready_utc=""
deadline=$((SECONDS + READY_TIMEOUT))
while (( SECONDS < deadline )); do
  for pod in $(kubectl -n "$NS" get pods -l app=agent-worker -o jsonpath='{.items[*].metadata.name}'); do
    [[ " $before " == *" $pod "* ]] && continue
    replacement="$pod"
    ready="$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null || true)"
    if [[ "$ready" == "True" ]]; then
      ready_utc="$(utc)"
      break 2
    fi
  done
  sleep 1
done
[[ -n "$ready_utc" ]] || log "replacement did not become Ready within ${READY_TIMEOUT}s"
log "replacement ${replacement:-none} ready at ${ready_utc:-never}; waiting ${SETTLE_SECONDS}s for rebalance logs"
sleep "$SETTLE_SECONDS"

assignments="[]"
entries=()
for pod in $(kubectl -n "$NS" get pods -l app=agent-worker -o jsonpath='{.items[*].metadata.name}'); do
  while IFS= read -r line; do
    ts="${line%% *}"
    parts="$(grep -o "partition=[0-9]*" <<<"$line" | cut -d= -f2 | paste -sd, -)"
    entries+=("{\"pod\":\"$pod\",\"utc\":\"$ts\",\"partitions\":\"$parts\"}")
  done < <(kubectl -n "$NS" logs "$pod" --timestamps --since-time="$kill_utc" 2>/dev/null \
             | grep "Setting newly assigned partitions" || true)
done
if (( ${#entries[@]} )); then
  assignments="[$(IFS=,; echo "${entries[*]}")]"
fi

cat <<JSON
{"kill_utc":"$kill_utc","killed_pod":"$owner","killed_node":"$node","partition":$PARTITION,"grace_seconds":$GRACE,"replacement_pod":"$replacement","replacement_ready_utc":"$ready_utc","assignments_after_kill":$assignments}
JSON
