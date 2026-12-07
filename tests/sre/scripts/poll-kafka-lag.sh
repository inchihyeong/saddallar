#!/usr/bin/env bash
# Poll ai-chat-workers consumer lag per partition into a CSV and print a summary
# on Ctrl-C. Run on the host whose kube context is the Kafka cluster.
#
#   bash poll-kafka-lag.sh lag-wkill-r1.csv      # Ctrl-C when the experiment ends
#
# Each describe call starts a JVM, so the effective interval is INTERVAL + ~2 s.
set -uo pipefail

NS="${NS:-kafka}"
POD="${POD:-kafka-1-0}"
GROUP="${GROUP:-ai-chat-workers}"
TOPIC="${TOPIC:-ai.chat.request}"
INTERVAL="${INTERVAL:-1}"
OUT="${1:-lag-$(date -u +%Y%m%dT%H%M%SZ).csv}"

echo "utc,partition,current_offset,log_end_offset,lag,consumer_id" > "$OUT"

summary() {
  echo
  echo "== lag summary ($OUT)"
  awk -F, 'NR>1 && $5 ~ /^[0-9]+$/ {
      total[$1]+=$5; seen[$1]=1
      if (!(($1 SUBSEP $2) in cons)) cons[$1 SUBSEP $2]=$6
    }
    END {
      n=0; for (t in seen) times[++n]=t
      # insertion sort by timestamp string (ISO-8601 sorts lexically)
      for (i=2;i<=n;i++){v=times[i];j=i-1;while(j>0&&times[j]>v){times[j+1]=times[j];j--}times[j+1]=v}
      peak=-1; for (i=1;i<=n;i++) if (total[times[i]]>peak){peak=total[times[i]];pt=times[i];pi=i}
      zero=""; for (i=pi;i<=n;i++) if (total[times[i]]==0){zero=times[i];break}
      printf "samples=%d peak_total_lag=%d at %s\n", n, peak, pt
      printf "first total_lag=0 after peak: %s\n", (zero==""?"not reached":zero)
    }' "$OUT"
  echo "consumer changes per partition (utc partition consumer):"
  awk -F, 'NR>1 && $6!="" { if (last[$2]!=$6) { print "  " $1, $2, $6; last[$2]=$6 } }' "$OUT"
  exit 0
}
trap summary INT TERM

while true; do
  now="$(date -u +%Y-%m-%dT%H:%M:%S.%3NZ)"
  kubectl -n "$NS" exec "$POD" -- /opt/kafka/bin/kafka-consumer-groups.sh \
      --bootstrap-server localhost:9092 --describe --group "$GROUP" 2>/dev/null \
    | awk -v t="$now" -v topic="$TOPIC" '$2==topic {print t "," $3 "," $4 "," $5 "," $6 "," $7}' >> "$OUT"
  sleep "$INTERVAL"
done
