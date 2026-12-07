#!/usr/bin/env python3
"""Before/during/after analysis of an E1 run with one agent-worker killed mid-run.

Inputs are local artifacts only: the E1 stage jobs.csv and the kill timeline from
kill-agent-worker.sh (kill_utc, replacement_ready_utc). Completions are bucketed
by terminal time into windows; recovery is the first window after the kill that
starts `stable_windows` consecutive windows whose E2E p95 is back within
`p95_factor` x the pre-kill p95 and whose completion throughput is at least
`throughput_factor` x the pre-kill throughput.
"""

from __future__ import annotations

import argparse
import csv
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


def summarize(values: list[float]) -> dict:
    return {
        "p50_ms": percentile(values, 0.50),
        "p95_ms": percentile(values, 0.95),
        "p99_ms": percentile(values, 0.99),
        "max_ms": max(values) if values else None,
    }


def load_jobs(path: Path) -> list[dict]:
    jobs = []
    with path.open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            e2e = row.get("e2e_ms")
            jobs.append({
                "started": parse_utc(row.get("started_at_utc")),
                "terminal": parse_utc(row.get("terminal_at_utc")),
                "e2e_ms": float(e2e) if e2e not in (None, "") else None,
                "event": row.get("terminal_event") or "",
                "timed_out": row.get("timed_out") == "True",
                "late": row.get("late_terminal") == "True",
                "submit_error": bool(row.get("submit_error")),
            })
    return jobs


def outcome_counts(jobs: list[dict]) -> dict:
    return {
        "jobs": len(jobs),
        "completed_on_time": sum(1 for j in jobs if j["event"] == "AI_JOB_COMPLETED" and not j["late"]),
        "late_completed": sum(1 for j in jobs if j["event"] == "AI_JOB_COMPLETED" and j["late"]),
        "terminal_failed": sum(1 for j in jobs if j["event"] and j["event"] != "AI_JOB_COMPLETED"),
        "timed_out": sum(1 for j in jobs if j["timed_out"]),
        "never_terminal": sum(1 for j in jobs if not j["event"] and not j["submit_error"]),
        "submit_failed": sum(1 for j in jobs if j["submit_error"]),
    }


def analyze(
    jobs: list[dict],
    *,
    kill: datetime,
    ready: datetime | None,
    window_seconds: int = 10,
    stable_windows: int = 3,
    p95_factor: float = 1.5,
    throughput_factor: float = 0.8,
) -> dict:
    started = [j for j in jobs if j["started"] is not None]
    if not started:
        raise ValueError("jobs.csv has no started jobs")
    origin = min(j["started"] for j in started)
    completed = [j for j in jobs if j["terminal"] is not None and j["e2e_ms"] is not None
                 and j["event"] == "AI_JOB_COMPLETED"]
    end = max(j["terminal"] for j in completed) if completed else kill

    windows = []
    count = math.ceil((end - origin).total_seconds() / window_seconds) + 1
    for index in range(count):
        w_start = origin + timedelta(seconds=index * window_seconds)
        w_end = w_start + timedelta(seconds=window_seconds)
        values = [j["e2e_ms"] for j in completed if w_start <= j["terminal"] < w_end]
        windows.append({
            "start_utc": w_start.isoformat(),
            "completions": len(values),
            "throughput_per_s": len(values) / window_seconds,
            **summarize(values),
        })

    def window_start(w):
        return parse_utc(w["start_utc"])

    pre = [w for w in windows if window_start(w) + timedelta(seconds=window_seconds) <= kill and w["completions"]]
    # Skip the first window (ramp-up) when there is enough baseline.
    baseline_windows = pre[1:] if len(pre) > 2 else pre
    baseline_values = [j["e2e_ms"] for j in completed if j["terminal"] < kill]
    baseline_p95 = percentile(baseline_values, 0.95)
    baseline_tput = (sum(w["completions"] for w in baseline_windows) / (len(baseline_windows) * window_seconds)
                     if baseline_windows else None)

    def healthy(w):
        return (
            w["completions"] > 0
            and baseline_p95 is not None and w["p95_ms"] is not None
            and w["p95_ms"] <= baseline_p95 * p95_factor
            and baseline_tput is not None
            and w["throughput_per_s"] >= baseline_tput * throughput_factor
        )

    # Only windows fully inside the offered load count; the drain tail after the
    # last submission naturally has falling throughput and is not a degradation.
    load_end = max(j["started"] for j in started)
    post = [w for w in windows
            if window_start(w) >= kill and window_start(w) + timedelta(seconds=window_seconds) <= load_end]
    # Recovery must follow an actual degradation; if none happened, report it.
    first_bad = next((i for i, w in enumerate(post) if not healthy(w)), None)
    recovered_at = None
    if first_bad is not None:
        for i in range(first_bad, len(post) - stable_windows + 1):
            if all(healthy(w) for w in post[i:i + stable_windows]):
                recovered_at = window_start(post[i])
                break
    recovery = {
        "state": "NO_DEGRADATION_OBSERVED" if first_bad is None
        else "RECOVERED" if recovered_at else "NOT_RECOVERED",
        "degradation_start_utc": post[first_bad]["start_utc"] if first_bad is not None else None,
        "recovered_utc": recovered_at.isoformat() if recovered_at else None,
        "recovery_seconds_from_kill": (recovered_at - kill).total_seconds() if recovered_at else None,
        "criteria": {
            "window_seconds": window_seconds, "stable_windows": stable_windows,
            "p95_limit_ms": baseline_p95 * p95_factor if baseline_p95 else None,
            "throughput_min_per_s": baseline_tput * throughput_factor if baseline_tput else None,
        },
    }

    if recovered_at:
        boundary = recovered_at
    elif first_bad is None:
        boundary = kill  # no degradation: everything after the kill is "after"
    else:
        boundary = end + timedelta(seconds=1)  # never recovered: all of it is "during"
    phases = {}
    for name, lo, hi in (("before", origin, kill), ("during", kill, boundary),
                         ("after", boundary, end + timedelta(seconds=1))):
        phase_jobs = [j for j in started if lo <= j["started"] < hi]
        values = [j["e2e_ms"] for j in phase_jobs if j["event"] == "AI_JOB_COMPLETED" and not j["late"]
                  and j["e2e_ms"] is not None]
        phases[name] = {
            "from_utc": lo.isoformat(), "to_utc": hi.isoformat(),
            "seconds": round((hi - lo).total_seconds(), 1),
            **outcome_counts(phase_jobs), "e2e": summarize(values),
        }

    return {
        "kill_utc": kill.isoformat(),
        "replacement_ready_utc": ready.isoformat() if ready else None,
        "replacement_ready_seconds": (ready - kill).total_seconds() if ready else None,
        "baseline": {"e2e_p95_ms": baseline_p95, "throughput_per_s": baseline_tput},
        "overall": outcome_counts(jobs),
        "phases": phases,
        "recovery": recovery,
        "windows": windows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs-csv", required=True)
    parser.add_argument("--timeline-json", help="kill-agent-worker.sh output")
    parser.add_argument("--kill-utc", help="overrides timeline kill_utc")
    parser.add_argument("--ready-utc", help="overrides timeline replacement_ready_utc")
    parser.add_argument("--window-seconds", type=int, default=10)
    parser.add_argument("--output")
    args = parser.parse_args()
    try:
        timeline = json.loads(Path(args.timeline_json).read_text()) if args.timeline_json else {}
        kill = parse_utc(args.kill_utc or timeline.get("kill_utc"))
        if kill is None:
            raise ValueError("kill time is required (--kill-utc or --timeline-json)")
        ready = parse_utc(args.ready_utc or timeline.get("replacement_ready_utc"))
        result = analyze(load_jobs(Path(args.jobs_csv)), kill=kill, ready=ready, window_seconds=args.window_seconds)
        if timeline:
            result["timeline"] = timeline
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    rendered = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    fmt = lambda v: "-" if v is None else f"{v:.0f}"
    print(f"replacement ready after kill: {fmt(result['replacement_ready_seconds'])} s")
    for name, p in result["phases"].items():
        e = p["e2e"]
        print(f"{name:6s} {p['seconds']:>6}s jobs={p['jobs']} ok={p['completed_on_time']} late={p['late_completed']} "
              f"failed={p['terminal_failed']} timeout={p['timed_out']} never={p['never_terminal']} "
              f"e2e p50/p95/p99/max={fmt(e['p50_ms'])}/{fmt(e['p95_ms'])}/{fmt(e['p99_ms'])}/{fmt(e['max_ms'])}ms")
    r = result["recovery"]
    print(f"recovery: {r['state']} degradation_start={r['degradation_start_utc']} "
          f"recovered={r['recovered_utc']} ({fmt(r['recovery_seconds_from_kill'])} s after kill)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
