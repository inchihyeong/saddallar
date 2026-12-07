#!/usr/bin/env python3
"""Offline reconciliation of writer CSV rows and an API readback snapshot."""

import argparse
import csv
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sre_safety import SreInputError, validate_run_id


CORRECTNESS_FAILURES = {"ACKNOWLEDGED_WRITE_LOSS", "DUPLICATE", "RESPONSE_MISMATCH"}
DEGRADED_RESULTS = {"AMBIGUOUS_COMMITTED", "ERROR_RESPONSE_BUT_COMMITTED", "FAILED"}
INVALID_RESULTS = {"AUTH_INVALID", "OTHER_4XX", "CLIENT_EXCEPTION", "OTHER_HTTP_STATUS", "ORPHAN_ROW"}
CONTROL_MUST_BE_ZERO = CORRECTNESS_FAILURES | DEGRADED_RESULTS | INVALID_RESULTS
REQUEST_ID_RE = re.compile(r"^(?P<run_id>[a-z0-9]{4,8}):(?P<sequence>[0-9]{6,})$")
SCHEDULING_CLOCK_TOLERANCE_MS = 50.0
WRITER_ERROR_CLASSES = {
    "HTTP_2XX", "TIMEOUT", "NETWORK_TRANSPORT", "CLIENT_EXCEPTION", "AUTH_INVALID",
    "OTHER_4XX", "HTTP_5XX", "RESPONSE_MISMATCH", "OTHER_HTTP_STATUS",
}


def normalize_chat_id(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str) and value.isdigit() and int(value) > 0:
        return int(value)
    return None


def parse_timestamp(value, label):
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} is missing")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def percentile(values, quantile):
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    rank = (len(ordered) - 1) * quantile
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[lower]
    fraction = rank - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def classify_request(request, chat_rows_by_marker, chat_rows_by_id=None):
    """Classify transport outcome before interpreting an HTTP status."""
    marker = request.get("marker", "")
    matching = chat_rows_by_marker.get(marker, [])
    status_raw = request.get("http_status", "")
    try:
        status = int(status_raw)
    except (TypeError, ValueError):
        status = 0
    error = request.get("error_classification", "")
    response_id = normalize_chat_id(request.get("response_chat_id"))
    response_title = request.get("response_chat_title", "")

    if len(matching) > 1:
        return "DUPLICATE"
    if error in {"TIMEOUT", "NETWORK_TRANSPORT"}:
        return "AMBIGUOUS_COMMITTED" if matching else "FAILED"
    if error == "CLIENT_EXCEPTION":
        return "CLIENT_EXCEPTION"
    if error == "AUTH_INVALID" or status in (401, 403):
        return "AUTH_INVALID"
    if error == "OTHER_4XX" or 400 <= status < 500:
        return "OTHER_4XX"
    if error == "RESPONSE_MISMATCH":
        return "RESPONSE_MISMATCH"
    if error == "HTTP_5XX" or 500 <= status < 600:
        return "ERROR_RESPONSE_BUT_COMMITTED" if matching else "FAILED"
    if 200 <= status < 300:
        if response_title != marker or response_id is None:
            return "RESPONSE_MISMATCH"
        matching_id = (chat_rows_by_id or {}).get(response_id, [])
        if not matching:
            if matching_id:
                return "RESPONSE_MISMATCH"
            return "ACKNOWLEDGED_WRITE_LOSS"
        readback = matching[0]
        if normalize_chat_id(readback.get("chatId")) != response_id or readback.get("chatTitle") != marker:
            return "RESPONSE_MISMATCH"
        return "NORMAL"
    return "OTHER_HTTP_STATUS"


def _metadata_value(rows, field, label, invalid_reasons):
    values = {row.get(field, "") for row in rows}
    if len(values) != 1 or not next(iter(values), ""):
        invalid_reasons.append(f"{label}_MISSING_OR_MIXED")
        return None
    return next(iter(values))


def validate_artifacts(writer_rows, readback_artifact, run_id, settling_seconds):
    invalid_reasons = []
    if not isinstance(readback_artifact, dict):
        readback_artifact = {}
        invalid_reasons.append("READBACK_ARTIFACT_INVALID")
    if not writer_rows:
        return None, invalid_reasons + ["EMPTY_WRITER_CSV"]

    run_value = _metadata_value(writer_rows, "run_id", "WRITER_RUN_ID", invalid_reasons)
    profile = _metadata_value(writer_rows, "system_profile", "WRITER_PROFILE", invalid_reasons)
    mode = _metadata_value(writer_rows, "mode", "WRITER_MODE", invalid_reasons)
    if run_value is not None and run_value != run_id:
        invalid_reasons.append("WRITER_RUN_ID_MISMATCH")
    if mode is not None and mode not in {"control", "switchover"}:
        invalid_reasons.append("WRITER_MODE_INVALID")
    if profile is not None and profile not in {"low-cost", "ha"}:
        invalid_reasons.append("WRITER_PROFILE_INVALID")

    for field, expected in (("run_id", run_id), ("system_profile", profile), ("mode", mode)):
        if readback_artifact.get(field) != expected or expected is None:
            invalid_reasons.append(f"READBACK_{field.upper()}_MISMATCH")

    planned_values = set()
    rate_values = set()
    sequence_counts = Counter()
    completion_times = []
    parsed_rows = []
    marker_run_prefix = f"[SW:{run_id}:"
    for row in writer_rows:
        try:
            planned = int(row.get("planned_request_count", ""))
            if planned < 1:
                raise ValueError
            planned_values.add(planned)
        except (TypeError, ValueError):
            invalid_reasons.append("PLANNED_REQUEST_COUNT_MISSING_OR_INVALID")
        try:
            rate = float(row.get("write_rate", ""))
            if not math.isfinite(rate) or rate <= 0:
                raise ValueError
            rate_values.add(rate)
        except (TypeError, ValueError):
            invalid_reasons.append("WRITE_RATE_MISSING_OR_INVALID")

        request_id = row.get("request_id", "")
        match = REQUEST_ID_RE.fullmatch(request_id)
        if not match or match.group("run_id") != run_id:
            invalid_reasons.append("REQUEST_ID_INVALID")
            sequence = None
        else:
            sequence = int(match.group("sequence"))
            sequence_counts[sequence] += 1
            if sequence < 1:
                invalid_reasons.append("REQUEST_ID_INVALID")
        if not isinstance(row.get("marker"), str) or not row["marker"].startswith(marker_run_prefix):
            invalid_reasons.append("REQUEST_MARKER_INVALID")
        elif sequence is not None and row["marker"] != f"[SW:{run_id}:{sequence:06d}]":
            invalid_reasons.append("REQUEST_MARKER_SEQUENCE_MISMATCH")
        try:
            parse_timestamp(row.get("intended_send_ts"), "intended_send_ts")
        except (TypeError, ValueError):
            invalid_reasons.append("INTENDED_SEND_TIMESTAMP_INVALID")
        try:
            parse_timestamp(row.get("actual_send_ts"), "actual_send_ts")
        except (TypeError, ValueError):
            invalid_reasons.append("ACTUAL_SEND_TIMESTAMP_INVALID")
        try:
            completion_times.append(parse_timestamp(row.get("completion_ts"), "completion_ts"))
        except (TypeError, ValueError):
            invalid_reasons.append("COMPLETION_TIMESTAMP_INVALID")
        try:
            latency = float(row.get("latency_ms", ""))
            if not math.isfinite(latency) or latency < 0:
                raise ValueError
        except (TypeError, ValueError):
            invalid_reasons.append("LATENCY_INVALID")
        if row.get("error_classification", "") not in WRITER_ERROR_CLASSES:
            invalid_reasons.append("ERROR_CLASSIFICATION_INVALID")
        try:
            delay = float(row.get("scheduling_delay_ms", ""))
            # Older writer CSVs derived the delay from the wall clock, which WSL
            # time sync slews; tolerate that small negative jitter.
            if not math.isfinite(delay) or delay < -SCHEDULING_CLOCK_TOLERANCE_MS:
                raise ValueError
        except (TypeError, ValueError):
            invalid_reasons.append("SCHEDULING_DELAY_INVALID")
        parsed_rows.append((row, sequence))

    if len(planned_values) != 1:
        invalid_reasons.append("PLANNED_REQUEST_COUNT_MISSING_OR_MIXED")
        planned_count = None
    else:
        planned_count = next(iter(planned_values))
        observed_sequences = set(sequence_counts)
        expected_sequences = set(range(1, planned_count + 1))
        if observed_sequences != expected_sequences:
            invalid_reasons.append("REQUEST_SEQUENCE_MISSING_OR_OUT_OF_RANGE")
    if any(count > 1 for count in sequence_counts.values()):
        invalid_reasons.append("REQUEST_SEQUENCE_DUPLICATE")
    if len(rate_values) != 1:
        invalid_reasons.append("WRITE_RATE_MISSING_OR_MIXED")
    write_rate = next(iter(rate_values)) if len(rate_values) == 1 else None

    if completion_times:
        try:
            captured_at = parse_timestamp(readback_artifact.get("captured_at_utc"), "captured_at_utc")
            earliest_capture = max(completion_times) + timedelta(seconds=settling_seconds)
            if captured_at < earliest_capture:
                invalid_reasons.append("READBACK_SETTLING_TIME_INSUFFICIENT")
        except (TypeError, ValueError):
            invalid_reasons.append("READBACK_CAPTURE_TIMESTAMP_INVALID")
    else:
        invalid_reasons.append("NO_VALID_COMPLETION_TIMESTAMP")

    chats = readback_artifact.get("chats")
    if not isinstance(chats, list):
        invalid_reasons.append("READBACK_CHATS_INVALID")
        chats = []
    elif any(
        not isinstance(chat, dict)
        or normalize_chat_id(chat.get("chatId")) is None
        or not isinstance(chat.get("chatTitle"), str)
        for chat in chats
    ):
        invalid_reasons.append("READBACK_CHAT_ENTRY_INVALID")

    return {
        "mode": mode,
        "system_profile": profile,
        "planned_request_count": planned_count,
        "write_rate": write_rate,
        "rows": parsed_rows,
        "chats": chats,
        "completion_times": completion_times,
    }, sorted(set(invalid_reasons))


def recovery_observation(parsed_rows, classifications, *, promote_utc, control_p99_ms, write_rate):
    promote = parse_timestamp(promote_utc, "promote-utc")
    onset_lookback = promote - timedelta(seconds=30)
    latency_limit_ms = max(1000.0, control_p99_ms * 2.0)
    stability_seconds = 10.0
    stable_request_count = max(1, math.ceil(write_rate * stability_seconds))
    outcome_by_id = {item["request_id"]: item for item in classifications}
    observed = []
    for row, sequence in parsed_rows:
        if sequence is None:
            continue
        try:
            actual_send = parse_timestamp(row.get("actual_send_ts"), "actual_send_ts")
            completion = parse_timestamp(row.get("completion_ts"), "completion_ts")
            if actual_send < onset_lookback:
                continue
        except (TypeError, ValueError):
            continue
        outcome = outcome_by_id.get(row.get("request_id"), {}).get("classification")
        try:
            latency = float(row.get("latency_ms", ""))
        except (TypeError, ValueError):
            latency = math.inf
        observed.append({
            "sequence": sequence,
            "actual_send": actual_send,
            "completion": completion,
            "classification": outcome,
            "latency_ms": latency,
            "client_error": row.get("error_classification", "") not in {"", "HTTP_2XX"},
        })
    observed.sort(key=lambda item: (item["actual_send"], item["sequence"]))
    anomalies = [item for item in observed if item["classification"] != "NORMAL"]
    disruptions = [
        item for item in observed
        if item["classification"] != "NORMAL" or item["latency_ms"] > latency_limit_ms
    ]
    eligible = [
        item for item in observed
        if item["actual_send"] >= promote
    ]
    onset = disruptions[0]["actual_send"] if disruptions else None

    def stable(item):
        return (
            item["classification"] == "NORMAL"
            and not item["client_error"]
            and item["latency_ms"] <= latency_limit_ms
        )

    stable_start = None
    stable_end = None
    if onset is not None:
        after_onset = [item for item in eligible if item["actual_send"] > onset]
        for start in range(0, len(after_onset) - stable_request_count + 1):
            window = after_onset[start:start + stable_request_count]
            if (
                all(stable(item) for item in window)
                and (window[-1]["actual_send"] - window[0]["actual_send"]).total_seconds() <= stability_seconds
            ):
                stable_start = start
                stable_end = start + stable_request_count
                break

    relapse = False
    slow_request_count = 0
    recover_at = None
    if stable_end is not None:
        after_onset = [item for item in eligible if item["actual_send"] > onset]
        stable_window = after_onset[stable_start:stable_end]
        stable_window_last_send = stable_window[-1]["actual_send"]
        recover_at = stable_window[0]["actual_send"]
        post_stable = [item for item in eligible if item["actual_send"] > stable_window_last_send]
        relapse = any(
            item["classification"] != "NORMAL"
            for item in post_stable
        )
        slow_request_count = sum(
            item["classification"] == "NORMAL" and item["latency_ms"] > latency_limit_ms
            for item in post_stable
        )
    error_window = None
    if anomalies:
        error_window = {
            "start_utc": anomalies[0]["actual_send"].isoformat(),
            "end_utc": anomalies[-1]["actual_send"].isoformat(),
            "anomaly_count": len(anomalies),
        }
    disruption_window = None
    if disruptions:
        disruption_window = {
            "start_utc": disruptions[0]["actual_send"].isoformat(),
            "end_utc": disruptions[-1]["actual_send"].isoformat(),
            "disruption_count": len(disruptions),
        }
    state = (
        "NO_DISRUPTION_OBSERVED"
        if not disruptions
        else "RELAPSE"
        if relapse
        else "RECOVERED"
        if recover_at is not None
        else "NOT_REACHED"
    )
    return {
        "state": state,
        "promote_utc": promote.isoformat(),
        "onset_utc": onset.isoformat() if onset else None,
        "t_recover_utc": recover_at.isoformat() if recover_at else None,
        "observed_recovery_seconds": (recover_at - promote).total_seconds() if recover_at else None,
        "error_window": error_window,
        "disruption_window": disruption_window,
        "slow_request_count": slow_request_count,
        "stable_request_count": stable_request_count,
        "stability_seconds": stability_seconds,
        "control_relative_latency_limit_ms": latency_limit_ms,
        "eligible_post_promote_request_count": len(eligible),
        "definition": "Disruption onset is the first non-NORMAL classification or control-relative slow request within the 30-second pre-promote lookback; recovery is the first stable post-onset K-request group sent at or after promote. error_window covers non-NORMAL classifications only. Relapse requires a later non-NORMAL classification; slow NORMAL requests are counted separately.",
    }


def reconcile(
    writer_rows,
    readback_artifact,
    run_id,
    *,
    settling_seconds=60,
    promote_utc=None,
    control_p99_ms=None,
    control_max_scheduling_delay_ms=1000.0,
):
    parsed, invalid_reasons = validate_artifacts(writer_rows, readback_artifact, run_id, settling_seconds)
    if parsed is None:
        parsed = {"mode": None, "system_profile": None, "planned_request_count": None, "write_rate": None, "rows": [], "chats": []}

    mode = parsed["mode"] or "unknown"
    current_run_chats = [
        chat for chat in parsed["chats"]
        if isinstance(chat, dict)
        and isinstance(chat.get("chatTitle"), str)
        and chat["chatTitle"].startswith(f"[SW:{run_id}:")
    ]
    by_marker = defaultdict(list)
    by_id = defaultdict(list)
    for chat in parsed["chats"]:
        if isinstance(chat, dict):
            chat_id = normalize_chat_id(chat.get("chatId"))
            if chat_id is not None:
                by_id[chat_id].append(chat)
    for chat in current_run_chats:
        by_marker[chat["chatTitle"]].append(chat)

    request_markers = set()
    request_rows_by_id = {}
    classifications = []
    counts = Counter()
    delays = []
    latencies = []
    for request, sequence in parsed["rows"]:
        marker = request.get("marker", "")
        request_markers.add(marker)
        request_rows_by_id[request.get("request_id", "")] = request
        result = classify_request(request, by_marker, by_id)
        counts[result] += 1
        try:
            delays.append(float(request.get("scheduling_delay_ms", "")))
        except (TypeError, ValueError):
            pass
        try:
            latency = float(request.get("latency_ms", ""))
            if math.isfinite(latency):
                latencies.append(latency)
        except (TypeError, ValueError):
            pass
        classifications.append({
            "request_id": request.get("request_id", ""),
            "marker": marker,
            "http_status": request.get("http_status", ""),
            "error_classification": request.get("error_classification", ""),
            "response_chat_id": request.get("response_chat_id", ""),
            "classification": result,
            "readback_present": bool(by_marker.get(marker)),
        })

    orphans = []
    for chat in current_run_chats:
        marker = chat["chatTitle"]
        if marker not in request_markers:
            orphans.append({"chat_id": chat.get("chatId"), "marker": marker, "classification": "ORPHAN_ROW"})
    counts["ORPHAN_ROW"] += len(orphans)
    classifications.extend(orphans)

    invalid_reasons.extend(key for key in INVALID_RESULTS if counts[key] > 0)
    if mode == "switchover":
        if not promote_utc or control_p99_ms is None:
            invalid_reasons.append("SWITCHOVER_RECOVERY_INPUTS_MISSING")
        elif parsed["write_rate"] is not None:
            try:
                recovery = recovery_observation(
                    parsed["rows"], classifications,
                    promote_utc=promote_utc,
                    control_p99_ms=control_p99_ms,
                    write_rate=parsed["write_rate"],
                )
            except (TypeError, ValueError) as error:
                invalid_reasons.append("PROMOTE_OR_CONTROL_P99_INVALID")
                recovery = {"state": "NOT_COMPUTED", "reason": str(error)}
        else:
            recovery = {"state": "NOT_COMPUTED", "reason": "writer rate missing"}
    else:
        recovery = None

    control_gate_reasons = []
    max_delay = max(delays) if delays else None
    if mode == "control":
        if any(name != "NORMAL" and count for name, count in counts.items()):
            control_gate_reasons.append("CONTROL_CONTAINS_NON_NORMAL_CLASSIFICATIONS")
        if max_delay is None or max_delay > control_max_scheduling_delay_ms:
            control_gate_reasons.append("CONTROL_SCHEDULING_DELAY_EXCEEDED")

    has_correctness_failure = any(counts[name] for name in CORRECTNESS_FAILURES)
    if invalid_reasons:
        verdict = "INVALID"
    elif mode == "control" and (control_gate_reasons or any(name != "NORMAL" and count for name, count in counts.items())):
        verdict = "CONTROL_GATE_FAIL"
    elif has_correctness_failure:
        verdict = "CORRECTNESS_FAIL"
    elif any(counts[name] for name in DEGRADED_RESULTS):
        verdict = "DEGRADED"
    else:
        verdict = "PASS"

    write_availability = {
        "normal_count": counts["NORMAL"],
        "ambiguous_count": counts["AMBIGUOUS_COMMITTED"],
        "error_response_committed_count": counts["ERROR_RESPONSE_BUT_COMMITTED"],
        "failed_count": counts["FAILED"],
        "max_latency_ms": max(latencies) if latencies else None,
        "max_scheduling_delay_ms": max_delay,
        "error_intervals": [
            {
                "request_id": item["request_id"],
                "classification": item["classification"],
                "actual_send_ts": request_rows_by_id.get(item["request_id"], {}).get("actual_send_ts"),
                "completion_ts": request_rows_by_id.get(item["request_id"], {}).get("completion_ts"),
            }
            for item in classifications
            if item.get("classification") in DEGRADED_RESULTS
        ],
    }
    persistence = {name: counts[name] for name in sorted(CORRECTNESS_FAILURES)}
    return {
        "schema_version": 2,
        "run_id": run_id,
        "system_profile": parsed["system_profile"],
        "mode": mode,
        "verdict": verdict,
        "invalid_reasons": sorted(set(invalid_reasons)),
        "control_gate_reasons": control_gate_reasons,
        "control_gate": {
            "state": (
                "CONTROL_GATE_PASS"
                if mode == "control" and verdict == "PASS"
                else "CONTROL_GATE_FAIL"
                if mode == "control" and verdict == "CONTROL_GATE_FAIL"
                else "INVALID"
                if mode == "control" and verdict == "INVALID"
                else None
            ),
            "reasons": sorted(set(control_gate_reasons + invalid_reasons)),
        },
        "control_zero_required": sorted(CONTROL_MUST_BE_ZERO) if mode == "control" else [],
        "counts": dict(sorted(counts.items())),
        "planned_request_count": parsed["planned_request_count"],
        "observed_request_record_count": len(writer_rows),
        "request_classifications": classifications,
        "orphan_rows": orphans,
        "active_current_run_chat_count": len(current_run_chats),
        "max_scheduling_delay_ms": max_delay,
        "control_max_scheduling_delay_ms": control_max_scheduling_delay_ms if mode == "control" else None,
        "control_latency_p99_ms": percentile(latencies, 0.99) if mode == "control" else None,
        "write_availability": write_availability,
        "persistence_reconciliation": persistence,
        "recovery": recovery,
        "note": "Reconciled through the authenticated application Chat read path; this does not verify PostgreSQL physical rows.",
    }


def load_writer_csv(path):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise SreInputError("Writer CSV contains no request records")
    return rows


def load_readback(path):
    with Path(path).open(encoding="utf-8") as stream:
        artifact = json.load(stream)
    if not isinstance(artifact, dict):
        raise SreInputError("Readback snapshot must be a JSON object")
    source = artifact.get("readback_source")
    if not isinstance(source, str) or "GET /api/v1/chats" not in source:
        raise SreInputError("Readback snapshot is not identified as the authenticated Chat API source")
    if not isinstance(artifact.get("chats"), list):
        raise SreInputError("Readback snapshot has no chats array")
    return artifact


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True, help="compact writer run ID, for example a7f3")
    parser.add_argument("--writer-csv", required=True)
    parser.add_argument("--readback-json", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--settling-seconds", type=float, default=60.0)
    parser.add_argument("--promote-utc", help="required for switchover recovery calculation")
    parser.add_argument("--control-p99-ms", type=float, help="p99 from a passing control reconciliation")
    parser.add_argument("--control-max-scheduling-delay-ms", type=float, default=1000.0)
    args = parser.parse_args()
    try:
        run_id = validate_run_id(args.run_id, compact=True)
        if not math.isfinite(args.settling_seconds) or args.settling_seconds < 0:
            raise SreInputError("--settling-seconds must be a non-negative number")
        if not math.isfinite(args.control_max_scheduling_delay_ms) or args.control_max_scheduling_delay_ms < 0:
            raise SreInputError("--control-max-scheduling-delay-ms must be non-negative")
        if args.control_p99_ms is not None and (not math.isfinite(args.control_p99_ms) or args.control_p99_ms < 0):
            raise SreInputError("--control-p99-ms must be a non-negative number")
        result = reconcile(
            load_writer_csv(args.writer_csv),
            load_readback(args.readback_json),
            run_id,
            settling_seconds=args.settling_seconds,
            promote_utc=args.promote_utc,
            control_p99_ms=args.control_p99_ms,
            control_max_scheduling_delay_ms=args.control_max_scheduling_delay_ms,
        )
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
            stream.write("\n")
    except (OSError, json.JSONDecodeError, SreInputError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    print(f"Reconciliation {result['verdict']}: {result['counts']}")
    return 0 if result["verdict"] in {"PASS", "DEGRADED"} else 1


if __name__ == "__main__":
    sys.exit(cli())
