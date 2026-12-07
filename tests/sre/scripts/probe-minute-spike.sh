#!/usr/bin/env bash
# Diagnose the latency spike that recurs at hh:mm:00-05 under B1 load.
# Run on a host whose kube context is the app cluster (CP), from the repo root.
#
#   # (1) Post-hoc, no load needed: per-Pod server time around each minute boundary
#   bash tests/sre/scripts/probe-minute-spike.sh pods 2026-09-27T12:48:00Z 2026-09-27T12:55:00Z
#
#   # (2) Live, while a plain B1 run (no Pod kill) is loading: non-idle DB sessions
#   #     sampled every second from :57 to :06 of each minute
#   DURATION=240 bash tests/sre/scripts/probe-minute-spike.sh db > db-minute.txt
#
# (1) tells whether all Backend Pods slow down together (shared dependency: DB,
# Redis, network) or only some (node/Pod local). (2) shows who is using the DB
# at the boundary. Output never includes credentials or query parameters.
set -euo pipefail

NS="${NS:-saddallar}"
SELECTOR="${SELECTOR:-app=backend}"
CMD="${1:?usage: probe-minute-spike.sh pods <from-utc> <to-utc> | db}"

case "$CMD" in
  pods)
    FROM="${2:?from-utc}"
    TO="${3:?to-utc}"
    for pod in $(kubectl -n "$NS" get pods -l "$SELECTOR" -o jsonpath='{.items[*].metadata.name}'); do
      node="$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.spec.nodeName}')"
      echo "== $pod ($node)"
      kubectl -n "$NS" logs "$pod" --since-time="$FROM" 2>/dev/null | python3 -c '
import json, sys
from collections import defaultdict
to = sys.argv[1].replace("Z", "")
buckets = defaultdict(list)
for line in sys.stdin:
    if "http_request_completed" not in line:
        continue
    try:
        rec = json.loads(line)
    except ValueError:
        continue
    ts = rec.get("@timestamp", "")[:19]
    if ts > to or rec.get("elapsedMs") is None:
        continue
    buckets[ts].append(int(rec["elapsedMs"]))
print("second_utc           n   avg   p99   max")
for ts in sorted(buckets):
    v = sorted(buckets[ts])
    sec = int(ts[17:19])
    if sec >= 57 or sec <= 6 or v[-1] >= 300:
        print(f"{ts} {len(v):4d} {sum(v)//len(v):5d} {v[max(0, int(len(v)*.99)-1)]:5d} {v[-1]:5d}")
' "$TO"
    done
    ;;
  db)
    DURATION="${DURATION:-240}"
    PRIMARY="$(kubectl -n "$NS" get pods -l cnpg.io/cluster=saddallar-db,cnpg.io/instanceRole=primary \
      -o jsonpath='{.items[0].metadata.name}')"
    echo "primary=$PRIMARY" >&2
    SQL="SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC','HH24:MI:SS.MS') AS utc,
                coalesce(application_name,'') AS app, coalesce(usename::text,'') AS db_user,
                state, coalesce(wait_event_type,'') AS wait_type, coalesce(wait_event,'') AS wait,
                round(extract(epoch FROM clock_timestamp()-query_start)::numeric*1000) AS running_ms,
                left(regexp_replace(query, '\\s+', ' ', 'g'), 90) AS query
         FROM pg_stat_activity
         WHERE state <> 'idle' AND pid <> pg_backend_pid() AND backend_type = 'client backend'
         ORDER BY running_ms DESC LIMIT 15;"
    end=$((SECONDS + DURATION))
    while (( SECONDS < end )); do
      sec=$((10#$(date -u +%S)))
      if (( sec >= 57 || sec <= 6 )); then
        kubectl -n "$NS" exec "$PRIMARY" -c postgres -- \
          psql -d saddallar -AtF ' | ' -c "$SQL" 2>/dev/null | sed 's/^/  /'
        echo "-- $(date -u +%H:%M:%S) sampled"
      fi
      sleep 1
    done
    ;;
  *)
    echo "unknown command: $CMD" >&2
    exit 2
    ;;
esac
