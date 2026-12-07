#!/usr/bin/env python3
"""Analyze k6 JSON completion points for a three-phase Backend recovery run."""

import argparse
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sre_safety import SreInputError, parse_duration_seconds


METRICS = {
    "completed": "http_reqs",
    "successful": "sre_successful_requests",
    "successful_duration": "sre_successful_request_duration",
    "errors": "sre_error_requests",
    "timeouts": "sre_timeout_errors",
    "dropped": "dropped_iterations",
}
ANCHOR_METRIC = "sre_run_anchor"


def parse_timestamp(value):
    if not isinstance(value, str):
        raise ValueError("k6 point has no timestamp")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def percentile(values, quantile):
    if not values:
        return None
    ordered = sorted(values)
    rank = (len(ordered) - 1) * quantile
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[lower]
    fraction = rank - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def load_k6_points(path):
    points = []
    wanted_metrics = set(METRICS.values()) | {ANCHOR_METRIC}
    with Path(path).open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"invalid k6 JSON line {line_number}") from error
            if not isinstance(record, dict):
                raise ValueError(f"k6 JSON line {line_number} must be an object")
            metric = record.get("metric")
            if record.get("type") != "Point" or metric not in wanted_metrics:
                continue
            data = record.get("data")
            if not isinstance(data, dict):
                raise ValueError(f"k6 JSON line {line_number} has invalid point data")
            value = data.get("value")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                continue
            tags = data.get("tags") or {}
            if not isinstance(tags, dict):
                raise ValueError(f"k6 JSON line {line_number} has invalid tags")
            phase = tags.get("phase")
            # Setup preflight HTTP samples must never enter workload analysis.
            # k6 dropped_iterations uses scenario tags and may not carry phase=load.
            if metric not in {ANCHOR_METRIC, METRICS["dropped"]} and phase != "load":
                continue
            if metric == METRICS["dropped"] and phase == "setup":
                continue
            points.append({
                "metric": metric,
                "time": parse_timestamp(data.get("time")),
                "value": float(value),
                "scenario": tags.get("scenario"),
                "phase": phase,
            })
    if not points:
        raise ValueError("raw output contained no relevant k6 Point records")
    return points


def run_anchor(points, *, allow_legacy=False, legacy_run_start=None):
    anchors = [point for point in points if point.get("metric") == ANCHOR_METRIC]
    if len(anchors) == 1:
        return anchors[0]["time"], "sre_run_anchor"
    if len(anchors) > 1:
        raise ValueError("raw output must contain exactly one sre_run_anchor point")
    if allow_legacy and legacy_run_start is not None:
        return parse_timestamp(legacy_run_start), "explicit_legacy_run_start"
    raise ValueError("raw output has no sre_run_anchor point; legacy fallback requires --allow-legacy-run-start")


def analyze_points(
    points,
    *,
    run_start,
    low_rate,
    low_seconds,
    high_seconds,
    recovery_seconds,
    window_seconds=10,
):
    if (
        window_seconds <= 0
        or not math.isfinite(low_rate)
        or low_rate <= 0
        or low_seconds <= 0
        or high_seconds <= 0
        or recovery_seconds <= 0
    ):
        raise ValueError("window_seconds and low_rate must be positive")
    recovery_start_seconds = low_seconds + high_seconds
    planned_end_seconds = recovery_start_seconds + recovery_seconds
    full_recovery_windows = math.floor(recovery_seconds / window_seconds)
    buckets = defaultdict(lambda: {
        "completed": 0.0,
        "successful": 0.0,
        "durations": [],
        "errors": 0.0,
        "timeouts": 0.0,
        "dropped": 0.0,
        "origin_scenarios": set(),
    })
    dropped_by_scenario = defaultdict(float)

    for point in points:
        if point.get("metric") == ANCHOR_METRIC:
            continue
        if point.get("phase") not in (None, "load") and point.get("metric") != METRICS["dropped"]:
            continue
        offset = (point["time"] - run_start).total_seconds()
        if offset < 0:
            continue
        # Completion time, not the originating scenario, assigns requests to windows.
        if offset < recovery_start_seconds or offset >= planned_end_seconds:
            if point["metric"] == METRICS["dropped"]:
                scenario = point.get("scenario")
                if scenario:
                    dropped_by_scenario[scenario] += point["value"]
            continue
        index = int((offset - recovery_start_seconds) // window_seconds)
        if index >= full_recovery_windows:
            # A partial final recovery window is reported as dropped metadata only;
            # it cannot be used to claim recovery.
            if point["metric"] == METRICS["dropped"] and point.get("scenario"):
                dropped_by_scenario[point["scenario"]] += point["value"]
            continue
        bucket = buckets[index]
        scenario = point.get("scenario")
        if scenario:
            bucket["origin_scenarios"].add(scenario)
        metric = point["metric"]
        value = point["value"]
        if metric == METRICS["completed"]:
            bucket["completed"] += value
        elif metric == METRICS["successful"]:
            bucket["successful"] += value
        elif metric == METRICS["successful_duration"]:
            bucket["durations"].append(value)
        elif metric == METRICS["errors"]:
            bucket["errors"] += value
        elif metric == METRICS["timeouts"]:
            bucket["timeouts"] += value
        elif metric == METRICS["dropped"]:
            bucket["dropped"] += value
            if scenario:
                dropped_by_scenario[scenario] += value

    windows = []
    for index in range(full_recovery_windows):
        start_seconds = recovery_start_seconds + index * window_seconds
        end_seconds = start_seconds + window_seconds
        bucket = buckets[index]
        completed = int(round(bucket["completed"]))
        successful = int(round(bucket["successful"]))
        success_rate = successful / completed if completed else None
        p95 = percentile(bucket["durations"], 0.95)
        p99 = percentile(bucket["durations"], 0.99)
        error_count = int(round(bucket["errors"]))
        timeout_count = int(round(bucket["timeouts"]))
        error_rate = error_count / completed if completed else None
        timeout_rate = timeout_count / completed if completed else None
        minimum_completed = 0.9 * low_rate * window_seconds
        enough_throughput = completed >= minimum_completed
        no_drops = bucket["dropped"] == 0
        meets_slo = bool(
            completed > 0
            and enough_throughput
            and no_drops
            and success_rate is not None
            and success_rate >= 0.999
            and p95 is not None
            and p95 < 300
            and p99 is not None
            and p99 < 500
            and error_rate is not None
            and error_rate < 0.001
            and timeout_rate is not None
            and timeout_rate < 0.001
        )
        windows.append({
            "window": index,
            "completion_start_utc": (run_start + timedelta(seconds=start_seconds)).isoformat(),
            "completion_end_utc": (run_start + timedelta(seconds=end_seconds)).isoformat(),
            "phase_by_completion_time": "normal_after",
            "origin_scenarios": sorted(bucket["origin_scenarios"]),
            "completed_count": completed,
            "minimum_completed_count": minimum_completed,
            "enough_throughput": enough_throughput,
            "successful_count": successful,
            "success_rate": success_rate,
            "p95_ms": p95,
            "p99_ms": p99,
            "error_count": error_count,
            "timeout_count": timeout_count,
            "timeout_rate": timeout_rate,
            "dropped_iterations": int(round(bucket["dropped"])),
            "no_drops": no_drops,
            "meets_user_slo": meets_slo,
        })

    recovery_result = {"state": "NOT_RECOVERED", "recovery_time_seconds": None, "confirmed_at_utc": None}
    for index in range(max(0, len(windows) - 2)):
        trio = windows[index:index + 3]
        if all(window["meets_user_slo"] for window in trio):
            confirmation_seconds = recovery_start_seconds + (trio[-1]["window"] + 1) * window_seconds
            recovery_result = {
                "state": "RECOVERED",
                "recovery_time_seconds": confirmation_seconds - recovery_start_seconds,
                "confirmed_at_utc": (run_start + timedelta(seconds=confirmation_seconds)).isoformat(),
                "first_passing_window_utc": trio[0]["completion_start_utc"],
            }
            break

    return {
        "run_start_utc": run_start.isoformat(),
        "run_anchor_source": "sre_run_anchor",
        "low_rate": low_rate,
        "window_seconds": window_seconds,
        "recovery_start_utc": (run_start + timedelta(seconds=recovery_start_seconds)).isoformat(),
        "recovery_full_window_count": full_recovery_windows,
        "partial_final_window_excluded": recovery_seconds % window_seconds != 0,
        "slo": {
            "minimum_completion_fraction": 0.9,
            "success_rate_min": 0.999,
            "p95_ms_lt": 300,
            "p99_ms_lt": 500,
            "error_rate_lt": 0.001,
            "timeout_rate_lt": 0.001,
            "dropped_iterations_eq": 0,
        },
        "recovery": recovery_result,
        "dropped_iterations_by_origin_scenario": dict(sorted(dropped_by_scenario.items())),
        "windows": windows,
    }


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="k6 --out json raw output file")
    parser.add_argument("--low-rate", type=float, required=True, help="configured LOW_RATE in requests/second")
    parser.add_argument("--run-start-utc", help="legacy timestamp fallback only")
    parser.add_argument("--allow-legacy-run-start", action="store_true")
    parser.add_argument("--low-duration", required=True)
    parser.add_argument("--high-duration", required=True)
    parser.add_argument("--recovery-duration", required=True)
    parser.add_argument("--window-seconds", type=int, default=10)
    parser.add_argument("--output", help="optional JSON result path; stdout by default")
    args = parser.parse_args()

    try:
        if args.run_start_utc and not args.allow_legacy_run_start:
            raise SreInputError("--run-start-utc requires the explicit --allow-legacy-run-start flag")
        points = load_k6_points(args.input)
        anchor, anchor_source = run_anchor(
            points,
            allow_legacy=args.allow_legacy_run_start,
            legacy_run_start=args.run_start_utc,
        )
        if not math.isfinite(args.low_rate) or args.low_rate <= 0:
            raise SreInputError("--low-rate must be a positive number")
        result = analyze_points(
            points,
            run_start=anchor,
            low_rate=args.low_rate,
            low_seconds=parse_duration_seconds(args.low_duration, "low-duration"),
            high_seconds=parse_duration_seconds(args.high_duration, "high-duration"),
            recovery_seconds=parse_duration_seconds(args.recovery_duration, "recovery-duration"),
            window_seconds=args.window_seconds,
        )
        result["run_anchor_source"] = anchor_source
    except (OSError, ValueError, SreInputError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    rendered = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with output_path.open("x", encoding="utf-8") as output:
                output.write(rendered)
        except FileExistsError:
            print("ERROR: output already exists; choose a new path", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(cli())
