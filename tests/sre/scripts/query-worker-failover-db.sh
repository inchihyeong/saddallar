#!/usr/bin/env bash
# Read-only DB check of the worker-failover invariant for one E1 run.
# Run on a host whose kube context is the app cluster (CP).
#
#   bash tests/sre/scripts/query-worker-failover-db.sh E1-20260927-wkill-r1
#
# Invariant: every accepted AI job converges to exactly one business completion
# (COMPLETED, one assistant message, one job per chat), even if Kafka redelivery
# re-executed it (executions > 1 is allowed and reported, not a failure).
set -euo pipefail

RUN_ID="${1:?usage: query-worker-failover-db.sh <E1 run id>}"
[[ "$RUN_ID" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "invalid run id" >&2; exit 2; }
NS="${NS:-saddallar}"
PRIMARY="$(kubectl -n "$NS" get pods -l cnpg.io/cluster=saddallar-db,cnpg.io/instanceRole=primary \
  -o jsonpath='{.items[0].metadata.name}')"

read -r -d '' JOBS <<SQL || true
WITH jobs AS (
  SELECT c.chat_id, j.ai_job_id, j.status,
         (SELECT count(DISTINCT e.execution_id) FROM ai_job_events e WHERE e.ai_job_id = j.ai_job_id) AS executions,
         (SELECT count(*) FROM ai_job_events e
            WHERE e.ai_job_id = j.ai_job_id AND e.event_type = 'AI_JOB_COMPLETED') AS completed_events,
         (SELECT count(*) FROM messages m WHERE m.chat_id = c.chat_id AND m.role = 'ASSISTANT') AS assistant_messages,
         (SELECT count(*) FROM ai_jobs j2 WHERE j2.chat_id = c.chat_id) AS jobs_in_chat
  FROM chats c JOIN ai_jobs j ON j.chat_id = c.chat_id
  WHERE c.chat_title LIKE 'E1-${RUN_ID}-%'
)
SQL

SUMMARY="${JOBS}
SELECT count(*)                                              AS jobs,
       count(*) FILTER (WHERE status = 'COMPLETED')          AS completed,
       count(*) FILTER (WHERE status <> 'COMPLETED')         AS not_completed,
       count(*) FILTER (WHERE executions > 1)                AS re_executed,
       max(executions)                                       AS max_executions,
       count(*) FILTER (WHERE completed_events > 1)          AS multiple_completed_events,
       count(*) FILTER (WHERE assistant_messages <> 1)       AS assistant_message_violations,
       count(*) FILTER (WHERE jobs_in_chat <> 1)             AS job_count_violations
FROM jobs;"

DETAIL="${JOBS}
SELECT chat_id, ai_job_id, status, executions, completed_events, assistant_messages, jobs_in_chat
FROM jobs
WHERE executions > 1 OR status <> 'COMPLETED' OR assistant_messages <> 1 OR jobs_in_chat <> 1
ORDER BY chat_id;"

echo "primary=${PRIMARY} run=${RUN_ID}" >&2
kubectl -n "$NS" exec "$PRIMARY" -c postgres -- psql -d saddallar -v ON_ERROR_STOP=1 -c "$SUMMARY" -c "$DETAIL"
