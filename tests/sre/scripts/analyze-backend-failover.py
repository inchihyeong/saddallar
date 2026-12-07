#!/usr/bin/env python3
"""Second-level analysis of a B1 run where Backend Pods were terminated mid-run.

Inputs: k6-raw.jsonl from run-b1-capacity.py --raw-output and the timeline JSON
from kill-backend-pod.sh. Every load request is one http_req_duration point
(tags.phase == "load"); it is bucketed by completion second. Errors are any
status other than 200 (status 0 = transport failure; error_code 1050 = timeout).

Recovery: the second after the last unhealthy second following the action, if
it starts `stable_seconds` consecutive error-free seconds whose p99 is within the
limit max(slo_p99_ms, p99_factor x pre-action p99).
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sys


def parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamps must include a timezone")
    return parsed.astimezone(timezone.utc)


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = (len(ordered) - 1) * q
    low, high = math.floor(rank), math.ceil(rank)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def classify(status: str, error_code: str | None) -> str:
    if status == "200":
        return "ok"
    if status == "0":
        return "timeout" if error_code == "1050" else "transport"
    if status.startswith("5"):
        return f"http_{status}"
    return f"http_{status or 'unknown'}"


def load_requests(path: Path) -> list[dict]:
    requests = []
    with path.open(encoding="utf-8") as source:
        for line in source:
            if '"http_req_duration"' not in line or '"Point"' not in line:
                continue
            record = json.loads(line)
            data = record.get("data") or {}
            tags = data.get("tags") or {}
            if record.get("metric") != "http_req_duration" or tags.get("phase") != "load":
                continue
            requests.append({
                "time": parse_utc(data.get("time")),
                "ms": float(data.get("value", 0.0)),
                "class": classify(str(tags.get("status", "")), tags.get("error_code")),
            })
    if not requests:
        raise ValueError("no load http_req_duration points; was the run started with --raw-output?")
    return requests


def timeline_marks(timeline: dict) -> dict:
    """Derive routing milestones from kill-backend-pod.sh events."""
    action = parse_utc(timeline.get("action_utc"))
    initial = set(filter(None, (timeline.get("initial_endpoints") or "").split(",")))
    target = timeline.get("target_pod") or ""
    replicas = int(timeline.get("replicas") or len(initial) or 0)
    removed = restored = None
    for event in timeline.get("events", []):
        if event.get("type") != "endpoints":
            continue
        ready = set(filter(None, event.get("ready", "").split(",")))
        when = parse_utc(event.get("utc"))
        gone = (target not in ready) if target else not initial <= ready
        if removed is None and gone:
            removed = when
        replaced = (target not in ready) if target else not (initial & ready)
        if removed is not None and restored is None and replaced and len(ready) >= replicas:
            restored = when
    return {
        "action_utc": action,
        "first_endpoint_removed_utc": removed,
        "endpoints_restored_utc": restored,
    }


def analyze(requests: list[dict], marks: dict, *, stable_seconds: int = 5,
            slo_p99_ms: float = 500.0, p99_factor: float = 1.5) -> dict:
    action = marks["action_utc"]
    if action is None:
        raise ValueError("timeline has no action_utc")
    start = min(r["time"] for r in requests).replace(microsecond=0)
    end = max(r["time"] for r in requests)
    seconds = defaultdict(list)
    for r in requests:
        seconds[int((r["time"] - start).total_seconds())].append(r)

    series = []
    for index in range(int((end - start).total_seconds()) + 1):
        bucket = seconds.get(index, [])
        classes = Counter(r["class"] for r in bucket)
        ok_ms = [r["ms"] for r in bucket if r["class"] == "ok"]
        series.append({
            "second_utc": (start + timedelta(seconds=index)).isoformat(),
            "requests": len(bucket),
            "errors": len(bucket) - classes.get("ok", 0),
            "error_classes": {k: v for k, v in classes.items() if k != "ok"},
            "p99_ms": percentile(ok_ms, 0.99),
        })

    def at(entry):
        return parse_utc(entry["second_utc"])

    before = [r for r in requests if r["time"] < action]
    baseline_p99 = percentile([r["ms"] for r in before if r["class"] == "ok"], 0.99)
    limit = max(slo_p99_ms, (baseline_p99 or 0) * p99_factor)

    after_action = [s for s in series if at(s) >= action.replace(microsecond=0)]
    error_seconds = [s for s in after_action if s["errors"]]
    first_error = at(error_seconds[0]) if error_seconds else None
    last_error = at(error_seconds[-1]) if error_seconds else None

    def healthy(s):
        return s["requests"] > 0 and s["errors"] == 0 and (s["p99_ms"] is None or s["p99_ms"] <= limit)

    # Recovery is measured from the last unhealthy second, so a second wave of
    # errors (e.g. the replacement Pod stalling once it turns Ready) is not missed.
    unhealthy = [i for i, s in enumerate(after_action) if not healthy(s)]
    degraded_from = unhealthy[0] if unhealthy else None
    recovered = None
    if unhealthy and unhealthy[-1] + 1 + stable_seconds <= len(after_action):
        recovered = at(after_action[unhealthy[-1] + 1])

    after = [r for r in requests if r["time"] >= action]
    classes = Counter(r["class"] for r in after if r["class"] != "ok")
    overall = Counter(r["class"] for r in requests)

    def phase(lo, hi):
        chunk = [r for r in requests if lo <= r["time"] < hi]
        ok_ms = [r["ms"] for r in chunk if r["class"] == "ok"]
        errors = sum(1 for r in chunk if r["class"] != "ok")
        return {
            "requests": len(chunk), "errors": errors,
            "error_rate": errors / len(chunk) if chunk else None,
            "p50_ms": percentile(ok_ms, 0.5), "p95_ms": percentile(ok_ms, 0.95),
            "p99_ms": percentile(ok_ms, 0.99), "max_ms": max(ok_ms) if ok_ms else None,
        }

    boundary = recovered or (action if degraded_from is None else end + timedelta(seconds=1))
    rel = lambda t: round((t - action).total_seconds(), 1) if t else None  # noqa: E731
    return {
        "action_utc": action.isoformat(),
        "routing": {
            "endpoint_removed_after_s": rel(marks.get("first_endpoint_removed_utc")),
            "endpoints_restored_after_s": rel(marks.get("endpoints_restored_utc")),
        },
        "baseline_p99_ms": baseline_p99,
        "p99_limit_ms": limit,
        "errors_after_action": sum(classes.values()),
        "error_classes_after_action": dict(classes),
        "error_window": {
            "first_after_s": rel(first_error), "last_after_s": rel(last_error),
            "seconds_with_errors": len(error_seconds),
        },
        "recovery": {
            "state": "NO_IMPACT" if degraded_from is None else "RECOVERED" if recovered else "NOT_RECOVERED",
            "recovered_after_s": rel(recovered),
        },
        "overall": {"requests": len(requests), "errors": len(requests) - overall.get("ok", 0)},
        "phases": {
            "before": phase(start, action),
            "during": phase(action, boundary),
            "after": phase(boundary, end + timedelta(seconds=1)),
        },
        "series": series,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", required=True, help="k6-raw.jsonl")
    parser.add_argument("--timeline-json", required=True, help="kill-backend-pod.sh output")
    parser.add_argument("--output")
    args = parser.parse_args()
    try:
        timeline = json.loads(Path(args.timeline_json).read_text(encoding="utf-8"))
        result = analyze(load_requests(Path(args.raw)), timeline_marks(timeline))
        result["timeline"] = {k: v for k, v in timeline.items() if k != "events"}
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    if args.output:
        Path(args.output).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    fmt = lambda v: "-" if v is None else f"{v:.0f}"  # noqa: E731
    sec = lambda v: "-" if v is None else f"+{v}s"  # noqa: E731
    r = result
    print(f"mode={r['timeline'].get('mode')} target={r['timeline'].get('target_pod') or 'all'}")
    print(f"routing: endpoint removed {sec(r['routing']['endpoint_removed_after_s'])}, "
          f"restored {sec(r['routing']['endpoints_restored_after_s'])}")
    print(f"errors after action: {r['errors_after_action']} {r['error_classes_after_action']} "
          f"window {sec(r['error_window']['first_after_s'])}..{sec(r['error_window']['last_after_s'])} "
          f"({r['error_window']['seconds_with_errors']} s with errors)")
    for name, p in r["phases"].items():
        rate = "-" if p["error_rate"] is None else f"{p['error_rate'] * 100:.3f}%"
        print(f"{name:6s} req={p['requests']} errors={p['errors']} ({rate}) "
              f"p50/p95/p99/max={fmt(p['p50_ms'])}/{fmt(p['p95_ms'])}/{fmt(p['p99_ms'])}/{fmt(p['max_ms'])}ms")
    print(f"recovery: {r['recovery']['state']} {sec(r['recovery']['recovered_after_s'])} "
          f"(p99 limit {fmt(r['p99_limit_ms'])}ms, baseline p99 {fmt(r['baseline_p99_ms'])}ms)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
