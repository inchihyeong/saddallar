#!/usr/bin/env python3
"""Run one guarded B1 capacity rate and collect Prometheus/generator artifacts."""

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from sre_safety import (
    SreInputError,
    parse_duration_seconds,
    require_token_ttl,
    validate_base_url,
    validate_run_id,
    validate_system_profile,
)
from b1_auth_state import (
    AuthStateError,
    normalized_auth_state_path,
    persist_auth_state,
    refresh_auth_tokens,
    resolve_auth_credentials,
    validate_credentials,
)


SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[2]
K6_SCRIPT = REPO_ROOT / "tests" / "sre" / "k6" / "backend-capacity.js"
RESULTS_ROOT = REPO_ROOT / "tests" / "sre" / "results"
PROMETHEUS_PORT = 19090
PROMETHEUS_TIMEOUT_SECONDS = 5
DEFAULT_PROMETHEUS_STEP = "15s"
DEFAULT_PROMETHEUS_SETTLE_SECONDS = 35.0
DEFAULT_PROMETHEUS_BEFORE_PADDING_SECONDS = 30.0
DEFAULT_PROMETHEUS_AFTER_PADDING_SECONDS = 30.0

K6_ENV_KEYS = (
    "BASE_URL", "SRE_ALLOW_PROD", "EXPECTED_HOST", "RUN_ID", "SRE_SYSTEM_PROFILE",
    "SRE_TEST_USER_EMAIL", "RATE", "DURATION", "CHAT_PAGE_SIZE", "HTTP_TIMEOUT",
    "GRACEFUL_STOP", "TOKEN_SAFETY_MARGIN", "PRE_ALLOCATED_VUS", "MAX_VUS",
)
CAMPAIGN_ACCESS_TOKEN_ENV = "SRE_B1_CURRENT_ACCESS_TOKEN"
SAFE_PARENT_ENV_KEYS = (
    "PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL",
    "SSL_CERT_FILE", "SSL_CERT_DIR",
)

PROMETHEUS_QUERIES = {
    "chat_rps": 'sum(rate(http_server_requests_seconds_count{container="backend",endpoint="management",uri="/api/v1/chats",method="GET"}[1m]))',
    "server_p99_ms": '1000 * histogram_quantile(0.99, sum by (le) (rate(http_server_requests_seconds_bucket{container="backend",endpoint="management",uri="/api/v1/chats",method="GET"}[1m])))',
    "backend_cpu_cores": 'sum(rate(container_cpu_usage_seconds_total{namespace="saddallar",pod=~".*backend.*",container="backend"}[1m]))',
    "cpu_throttling_ratio": 'sum(rate(container_cpu_cfs_throttled_periods_total{namespace="saddallar",pod=~".*backend.*",container="backend"}[1m])) / sum(rate(container_cpu_cfs_periods_total{namespace="saddallar",pod=~".*backend.*",container="backend"}[1m]))',
    "hikari_active": 'max(hikaricp_connections_active{container="backend",endpoint="management"})',
    "hikari_pending": 'max(hikaricp_connections_pending{container="backend",endpoint="management"})',
    "http_5xx_rps": 'sum(rate(http_server_requests_seconds_count{container="backend",endpoint="management",status=~"5.."}[1m]))',
}
CORE_PROMETHEUS_METRICS = (
    "chat_rps", "server_p99_ms", "backend_cpu_cores", "hikari_active", "hikari_pending",
)
LOAD_METRIC_SUFFIX = "{phase:load}"
K6_FAILURE_ONLY_COUNTERS = {
    "sre_error_requests": "client_failure_count",
    "sre_http_401": "http_401_count",
    "sre_http_403": "http_403_count",
    "sre_http_429": "http_429_count",
    "sre_http_other_4xx": "http_other_4xx_count",
    "sre_http_5xx": "http_5xx_count",
    "sre_timeout_errors": "timeout_count",
    "sre_transport_errors": "transport_failure_count",
    "sre_semantic_failures": "semantic_failure_count",
    "sre_unexpected_http_status": "unexpected_status_count",
}


class RunnerError(RuntimeError):
    """Safe user-facing error without configuration values or secrets."""


def parse_env_file(path):
    """Read simple KEY=value assignments without shell expansion or echoing values."""
    values = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise RunnerError(f"Cannot read env file ({type(error).__name__})") from None

    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise RunnerError(f"Invalid env-file assignment at line {line_number}")
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise RunnerError(f"Invalid env-file key at line {line_number}")
        if name in values:
            raise RunnerError(f"Duplicate env-file key at line {line_number}")
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise RunnerError(f"Invalid quoted env value at line {line_number}")
            value = value[1:-1]
        values[name] = value
    return values


def effective_values(env_file, process_env=None):
    values = parse_env_file(env_file)
    source = os.environ if process_env is None else process_env
    # B1 identity and workload configuration have one source of truth: --env-file.
    # PROMETHEUS_URL is an explicit, non-secret convenience override.
    if "PROMETHEUS_URL" in source:
        values["PROMETHEUS_URL"] = source["PROMETHEUS_URL"]
    # The campaign sets this private process-environment key after its per-run TTL check.
    # A normal ambient ACCESS_TOKEN still cannot replace the env-file credential.
    campaign_token = source.get(CAMPAIGN_ACCESS_TOKEN_ENV)
    if campaign_token:
        values["ACCESS_TOKEN"] = campaign_token
    return values


def token_refresh_metadata(source):
    attempted = source.get("SRE_TOKEN_REFRESH_ATTEMPTED", "false").lower() == "true"
    succeeded = source.get("SRE_TOKEN_REFRESH_SUCCEEDED", "false").lower() == "true"
    try:
        count = max(0, int(source.get("SRE_TOKEN_REFRESH_COUNT", "0")))
    except (TypeError, ValueError):
        count = 0
    return {
        "token_refresh_attempted": attempted,
        "token_refresh_succeeded": succeeded,
        "token_refresh_count": count,
    }


def parse_default_gateway(route_output):
    for line in route_output.splitlines():
        match = re.match(r"^default\s+via\s+(\S+)(?:\s|$)", line.strip())
        if not match:
            continue
        gateway = match.group(1)
        import ipaddress
        try:
            address = ipaddress.ip_address(gateway)
        except ValueError:
            continue
        return f"[{gateway}]" if address.version == 6 else gateway
    raise RunnerError("No default gateway found in ip route output")


def detect_windows_host_gateway(route_runner=None):
    route_runner = subprocess.run if route_runner is None else route_runner
    safe_env = {key: os.environ[key] for key in SAFE_PARENT_ENV_KEYS if key in os.environ}
    try:
        result = route_runner(
            ["ip", "route"], capture_output=True, text=True, timeout=3,
            check=False, env=safe_env,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RunnerError(f"WSL gateway autodetection failed ({type(error).__name__})") from None
    if result.returncode != 0:
        raise RunnerError("WSL gateway autodetection failed (ip route returned non-zero)")
    gateway = parse_default_gateway(result.stdout)
    return f"http://{gateway}:{PROMETHEUS_PORT}"


def validate_prometheus_url(raw_url):
    try:
        parts = urlsplit(raw_url)
        port = parts.port
    except (TypeError, ValueError):
        raise RunnerError("PROMETHEUS_URL is malformed") from None
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise RunnerError("PROMETHEUS_URL must be an HTTP(S) base URL without credentials, query, or fragment")
    if port is not None and not 1 <= port <= 65535:
        raise RunnerError("PROMETHEUS_URL has an invalid port")
    return raw_url.rstrip("/")


def resolve_prometheus_url(cli_url=None, env_url=None, gateway_detector=None):
    if cli_url:
        return validate_prometheus_url(cli_url), "cli", None
    if env_url:
        return validate_prometheus_url(env_url), "env", None
    gateway_detector = detect_windows_host_gateway if gateway_detector is None else gateway_detector
    try:
        return validate_prometheus_url(gateway_detector()), "wsl-default-gateway", None
    except Exception as error:
        return None, "unavailable", f"Prometheus URL auto-detection failed ({type(error).__name__})"


def prometheus_get_json(url, timeout=PROMETHEUS_TIMEOUT_SECONDS):
    opener = build_opener(ProxyHandler({}))
    request = Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with opener.open(request, timeout=timeout) as response:
            body = response.read()
    except HTTPError as error:
        raise RunnerError(f"Prometheus returned HTTP {error.code}") from None
    except (URLError, TimeoutError, OSError) as error:
        raise RunnerError(f"Prometheus request failed ({type(error).__name__})") from None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RunnerError("Prometheus returned invalid JSON") from None
    if not isinstance(payload, dict):
        raise RunnerError("Prometheus returned an unexpected JSON shape")
    return payload


def prometheus_preflight(base_url, fetch_json=None):
    fetch_json = prometheus_get_json if fetch_json is None else fetch_json
    payload = fetch_json(base_url + "/api/v1/status/buildinfo")
    if payload.get("status") != "success":
        raise RunnerError("Prometheus buildinfo status was not success")
    data = payload.get("data")
    version = data.get("version") if isinstance(data, dict) else None
    return {"status": "AVAILABLE", "version": version if isinstance(version, str) else None}


def query_range_url(base_url, expression, start_epoch, end_epoch, step):
    query = urlencode({
        "query": expression,
        "start": f"{start_epoch:.3f}",
        "end": f"{end_epoch:.3f}",
        "step": step,
    })
    return f"{base_url}/api/v1/query_range?{query}"


def summarize_prometheus_response(payload, workload_start_epoch=None, workload_end_epoch=None):
    data = payload.get("data") if isinstance(payload, dict) else None
    series = data.get("result") if isinstance(data, dict) else None
    if not isinstance(series, list):
        series_count = None
        all_samples = []
    else:
        series_count = len(series)
        all_samples = []
        for item in series:
            points = item.get("values") if isinstance(item, dict) else None
            if not isinstance(points, list):
                continue
            for point in points:
                if not isinstance(point, list) or len(point) != 2:
                    continue
                try:
                    value = float(point[1])
                    timestamp = float(point[0])
                except (TypeError, ValueError):
                    continue
                if math.isfinite(value) and math.isfinite(timestamp):
                    all_samples.append((timestamp, value))

    if workload_start_epoch is None or workload_end_epoch is None:
        workload_samples = list(all_samples)
    else:
        workload_samples = [
            sample for sample in all_samples
            if workload_start_epoch <= sample[0] <= workload_end_epoch
        ]
    ordered_all = sorted(all_samples)
    ordered_workload = sorted(workload_samples)
    workload_values = [value for _, value in ordered_workload]
    workload_stats = {
        "min": min(workload_values) if workload_values else None,
        "max": max(workload_values) if workload_values else None,
        "average": sum(workload_values) / len(workload_values) if workload_values else None,
        "latest": ordered_workload[-1][1] if ordered_workload else None,
    }
    return {
        "series_count": series_count,
        "sample_count": len(ordered_all),
        "workload_sample_count": len(ordered_workload),
        "min": workload_stats["min"],
        "max": workload_stats["max"],
        "average": workload_stats["average"],
        "latest": workload_stats["latest"],
        "workload": workload_stats,
        "no_data": not ordered_workload,
        "no_series": series_count == 0 if series_count is not None else None,
    }


def summarize_prometheus_raw(raw):
    """Rebuild the Prometheus summary using only a saved query_range artifact."""
    if not isinstance(raw, dict) or not isinstance(raw.get("queries"), list):
        return {"status": "UNAVAILABLE", "metrics": {}, "failed_queries": []}
    workload_start = raw.get("workload_start_epoch")
    workload_end = raw.get("workload_end_epoch")
    summaries = {}
    failures = raw.get("failures") if isinstance(raw.get("failures"), list) else []
    successful_responses = 0
    for query in raw["queries"]:
        if not isinstance(query, dict) or not isinstance(query.get("name"), str):
            continue
        name = query["name"]
        response = query.get("response")
        if not isinstance(response, dict) or response.get("status") != "success":
            failures = failures + [{"name": name, "error_type": "InvalidSavedResponse"}]
            continue
        successful_responses += 1
        summaries[name] = summarize_prometheus_response(
            response, workload_start, workload_end,
        )
    core_available = all(
        summaries.get(name, {}).get("workload_sample_count", 0) > 0
        for name in CORE_PROMETHEUS_METRICS
    )
    status = "AVAILABLE" if core_available else "PARTIAL" if successful_responses else "UNAVAILABLE"
    return {"status": status, "metrics": summaries, "failed_queries": failures}


def collect_prometheus(
    base_url, start_epoch, end_epoch, step=DEFAULT_PROMETHEUS_STEP, fetch_json=None,
    before_padding_seconds=DEFAULT_PROMETHEUS_BEFORE_PADDING_SECONDS,
    after_padding_seconds=DEFAULT_PROMETHEUS_AFTER_PADDING_SECONDS,
):
    fetch_json = prometheus_get_json if fetch_json is None else fetch_json
    query_start_epoch = start_epoch - before_padding_seconds
    query_end_epoch = end_epoch + after_padding_seconds
    raw_queries = []
    summaries = {}
    failures = []
    for name, expression in PROMETHEUS_QUERIES.items():
        url = query_range_url(base_url, expression, query_start_epoch, query_end_epoch, step)
        try:
            response = fetch_json(url)
            if response.get("status") != "success":
                raise RunnerError("query_range status was not success")
            raw_queries.append({"name": name, "expression": expression, "response": response})
            summaries[name] = summarize_prometheus_response(response, start_epoch, end_epoch)
        except Exception as error:
            failures.append({"name": name, "error_type": type(error).__name__})
    required_data_available = all(
        summaries.get(name, {}).get("workload_sample_count", 0) > 0
        for name in CORE_PROMETHEUS_METRICS
    )
    if required_data_available:
        status = "AVAILABLE"
    elif raw_queries:
        status = "PARTIAL"
    else:
        status = "UNAVAILABLE"
    return {
        "raw": {
            "status": status,
            "start_epoch": query_start_epoch,
            "end_epoch": query_end_epoch,
            "workload_start_epoch": start_epoch,
            "workload_end_epoch": end_epoch,
            "before_padding_seconds": before_padding_seconds,
            "after_padding_seconds": after_padding_seconds,
            "step": step, "queries": raw_queries, "failures": failures,
        },
        "summary": {"status": status, "metrics": summaries, "failed_queries": failures},
    }


def redact_secret(text, access_token):
    text = str(text)
    if access_token:
        text = text.replace(access_token, "[REDACTED_ACCESS_TOKEN]")
    text = re.sub(
        r"(?i)authorization\s*:\s*(?:bearer\s+)?[^\r\n]*",
        "[REDACTED_AUTHORIZATION]",
        text,
    )
    return text


def write_json_artifact(path, payload, access_token):
    serialized = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    path = Path(path)
    path.write_text(redact_secret(serialized, access_token), encoding="utf-8")
    path.chmod(0o600)


def build_k6_command(k6_binary, summary_path, raw_path=None):
    command = [k6_binary, "run", "--summary-export", str(summary_path)]
    if raw_path is not None:
        # Per-request samples (status, timings, error_code) for second-level
        # failure timelines. Tokens are never tagged, so the file holds no secret.
        command += ["--out", f"json={raw_path}"]
    return command + [str(K6_SCRIPT)]


def build_k6_environment(config, parent_env=None):
    parent_env = os.environ if parent_env is None else parent_env
    child_env = {key: parent_env[key] for key in SAFE_PARENT_ENV_KEYS if key in parent_env}
    child_env.update({key: str(config[key]) for key in K6_ENV_KEYS if key in config and config[key] is not None})
    child_env["ACCESS_TOKEN"] = config["ACCESS_TOKEN"]
    return child_env


def scrub_summary_file(path, access_token):
    path = Path(path)
    if not path.exists():
        return False
    content = path.read_text(encoding="utf-8", errors="replace")
    sanitized = redact_secret(content, access_token)
    if sanitized != content:
        path.write_text(sanitized, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return True


def run_k6(command, child_env, summary_path, log_path, access_token, process_runner=None):
    process_runner = subprocess.run if process_runner is None else process_runner
    execution_error = None
    try:
        result = process_runner(command, env=child_env, capture_output=True, text=True, check=False)
        return_code = int(result.returncode)
        stdout = result.stdout or ""
        stderr = result.stderr or ""
    except Exception as error:
        return_code = 127
        execution_error = f"k6 launch failed ({type(error).__name__})"
        stdout = ""
        stderr = redact_secret(str(error), access_token)
    log_text = "[stdout]\n" + redact_secret(stdout, access_token) + "\n[stderr]\n" + redact_secret(stderr, access_token)
    if execution_error:
        log_text += "\n[runner_error]\n" + execution_error
    Path(log_path).write_text(log_text.rstrip() + "\n", encoding="utf-8")
    Path(log_path).chmod(0o600)
    summary_exists = scrub_summary_file(summary_path, access_token)
    return return_code, execution_error, summary_exists


def _k6_metric(summary, name, *, phase_load=False):
    metrics = summary.get("metrics") if isinstance(summary, dict) else None
    if not isinstance(metrics, dict):
        return None
    if phase_load and f"{name}{LOAD_METRIC_SUFFIX}" in metrics:
        return metrics[f"{name}{LOAD_METRIC_SUFFIX}"]
    return metrics.get(name)


def _k6_raw_field(metric, key):
    if not isinstance(metric, dict):
        return None
    if key in metric:
        return metric[key]
    # Keep support for older local synthetic artifacts, but prefer the
    # flattened k6 v2.3.0 summary-export schema above.
    values = metric.get("values")
    return values.get(key) if isinstance(values, dict) else None


def _parse_k6_number(raw):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def parse_k6_metric_count(summary, name, *, phase_load=False):
    metric = _k6_metric(summary, name, phase_load=phase_load)
    raw = _k6_raw_field(metric, "count")
    if raw is None:
        raw = _k6_raw_field(metric, "value")
    return _parse_k6_number(raw)


def parse_k6_metric_rate(summary, name, *, phase_load=False):
    metric = _k6_metric(summary, name, phase_load=phase_load)
    raw = _k6_raw_field(metric, "value")
    if raw is None:
        raw = _k6_raw_field(metric, "rate")
    return _parse_k6_number(raw)


def parse_k6_metric_value(summary, name, key, *, phase_load=False):
    metric = _k6_metric(summary, name, phase_load=phase_load)
    return _parse_k6_number(_k6_raw_field(metric, key))


def load_k6_summary(path):
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def summarize_k6(summary, exit_code):
    metrics = summary.get("metrics") if isinstance(summary, dict) else None
    summary_available = isinstance(metrics, dict)
    dropped_metric = _k6_metric(summary, "dropped_iterations") if summary_available else None
    dropped = parse_k6_metric_count(summary, "dropped_iterations") if dropped_metric is not None else None
    failure_counts = {
        output_name: (
            0.0 if _k6_metric(summary, metric_name, phase_load=True) is None
            else parse_k6_metric_count(summary, metric_name, phase_load=True)
        )
        for metric_name, output_name in K6_FAILURE_ONLY_COUNTERS.items()
    } if summary_available else {}
    invalid_failure_counters = [
        name for name, output_name in K6_FAILURE_ONLY_COUNTERS.items()
        if _k6_metric(summary, name, phase_load=True) is not None
        and failure_counts.get(output_name) is None
    ]
    errors = failure_counts.get("client_failure_count")
    request_fail_rate = (
        parse_k6_metric_rate(summary, "http_req_failed", phase_load=True)
        if summary_available else None
    )
    if request_fail_rate is not None and request_fail_rate > 0:
        errors = max(errors or 0.0, 1.0)
    http_reqs = parse_k6_metric_count(summary, "http_reqs") if summary_available else None
    successful_requests = (
        parse_k6_metric_count(summary, "sre_successful_requests")
        if summary_available else None
    )
    checks_rate = parse_k6_metric_rate(summary, "checks", phase_load=True) if summary_available else None
    successful_requests_rate = (
        parse_k6_metric_rate(summary, "sre_successful_requests")
        if summary_available else None
    )
    successful_latency = {
        "p50_ms": parse_k6_metric_value(
            summary, "sre_successful_request_duration", "p(50)", phase_load=True,
        ) if summary_available else None,
        "p95_ms": parse_k6_metric_value(
            summary, "sre_successful_request_duration", "p(95)", phase_load=True,
        ) if summary_available else None,
        "p99_ms": parse_k6_metric_value(
            summary, "sre_successful_request_duration", "p(99)", phase_load=True,
        ) if summary_available else None,
        "max_ms": parse_k6_metric_value(
            summary, "sre_successful_request_duration", "max", phase_load=True,
        ) if summary_available else None,
    }
    missing_core_metrics = [
        name for name, value in (
            ("http_reqs.count", http_reqs),
            ("checks{phase:load}.value", checks_rate),
            ("http_req_failed{phase:load}.value", request_fail_rate),
            ("sre_successful_requests.count", successful_requests),
            ("sre_successful_requests.rate", successful_requests_rate),
            ("sre_successful_request_duration{phase:load}.p(50)", successful_latency["p50_ms"]),
            ("sre_successful_request_duration{phase:load}.p(95)", successful_latency["p95_ms"]),
            ("sre_successful_request_duration{phase:load}.p(99)", successful_latency["p99_ms"]),
            ("sre_successful_request_duration{phase:load}.max", successful_latency["max_ms"]),
        ) if value is None
    ]
    if dropped_metric is None and summary_available and not missing_core_metrics:
        dropped = 0.0
    return {
        "summary_available": summary_available,
        "core_metrics_valid": summary_available and not missing_core_metrics,
        "missing_core_metrics": missing_core_metrics,
        "exit_code": exit_code,
        "nonzero_exit": exit_code is not None and exit_code != 0,
        "dropped_iterations": dropped,
        "dropped_iterations_metric_present": dropped_metric is not None,
        "client_failure_count": errors,
        "http_req_failed_rate": request_fail_rate,
        "failure_counters": failure_counts,
        "invalid_failure_counters": invalid_failure_counters,
        "http_reqs": http_reqs,
        "successful_requests": successful_requests,
        "checks_rate": checks_rate,
        "successful_requests_rate": successful_requests_rate,
        "successful_latency": successful_latency,
    }


def classify_run(k6_summary, exit_code, prometheus_status):
    k6 = summarize_k6(k6_summary, exit_code)
    reasons = []
    if not k6["summary_available"]:
        reasons.append("K6_SUMMARY_MISSING_OR_INVALID")
    if k6["summary_available"] and not k6["core_metrics_valid"]:
        reasons.append("K6_CORE_METRICS_MISSING_OR_INVALID")
    if k6["invalid_failure_counters"]:
        reasons.append("K6_FAILURE_COUNTER_INVALID")
    dropped = k6["dropped_iterations"]
    if k6["dropped_iterations_metric_present"] and dropped is None:
        reasons.append("DROPPED_ITERATIONS_METRIC_INVALID")
    elif (
        isinstance(dropped, (int, float))
        and not isinstance(dropped, bool)
        and dropped > 0
    ):
        reasons.append("DROPPED_ITERATIONS_NONZERO")
    if exit_code is None:
        reasons.append("K6_EXIT_CODE_MISSING")
    if k6["nonzero_exit"]:
        reasons.append("K6_NONZERO_EXIT_OR_THRESHOLD_FAILURE")
    if (k6["client_failure_count"] or 0) > 0:
        reasons.append("CLIENT_FAILURE_OBSERVED")
    if prometheus_status != "AVAILABLE":
        reasons.append("PROMETHEUS_UNAVAILABLE_OR_PARTIAL")
    invalid = any(reason in reasons for reason in (
        "K6_SUMMARY_MISSING_OR_INVALID", "K6_CORE_METRICS_MISSING_OR_INVALID",
        "K6_FAILURE_COUNTER_INVALID", "DROPPED_ITERATIONS_METRIC_INVALID", "K6_EXIT_CODE_MISSING",
        "PROMETHEUS_UNAVAILABLE_OR_PARTIAL",
    ))
    status = "INVALID" if invalid else "FAIL" if reasons else "PASS"
    return status, reasons, k6


def rebuild_result_summary(result_dir):
    """Reclassify an existing run from local artifacts only; performs no I/O outside the result dir."""
    result_dir = Path(result_dir)
    try:
        metadata = json.loads((result_dir / "metadata.json").read_text(encoding="utf-8"))
        raw_prometheus = json.loads((result_dir / "prometheus-raw.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RunnerError(f"Cannot read saved result artifact ({type(error).__name__})") from None
    if not isinstance(metadata, dict) or not isinstance(raw_prometheus, dict):
        raise RunnerError("Saved metadata or Prometheus artifact has an invalid structure")
    k6_summary = load_k6_summary(result_dir / "k6-summary.json")

    exit_code = metadata.get("k6_exit_code")
    if not isinstance(exit_code, int) or isinstance(exit_code, bool):
        # Earlier runner versions put the subprocess code only in metrics-summary.
        try:
            previous = json.loads((result_dir / "metrics-summary.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            previous = None
        previous_k6 = previous.get("k6") if isinstance(previous, dict) else None
        exit_code = previous_k6.get("exit_code") if isinstance(previous_k6, dict) else None
    if not isinstance(exit_code, int) or isinstance(exit_code, bool):
        exit_code = None

    prometheus_summary = summarize_prometheus_raw(raw_prometheus)
    run_status, stop_reasons, k6_summary_values = classify_run(
        k6_summary, exit_code, prometheus_summary["status"],
    )
    if metadata.get("k6_launch_error_type"):
        stop_reasons = ["K6_LAUNCH_FAILED"] + stop_reasons
        run_status = "INVALID"

    output = {
        "schema_version": 1,
        "run_id": metadata.get("run_id"),
        "system_profile": metadata.get("system_profile"),
        "rate": metadata.get("rate"),
        "duration": metadata.get("duration"),
        "start_utc": metadata.get("start_utc"),
        "end_utc": metadata.get("end_utc"),
        "run_status": run_status,
        "stop_reasons": stop_reasons,
        "k6": k6_summary_values,
        "prometheus": prometheus_summary,
    }
    for key in (
        "auth_source", "token_refresh_attempted", "token_refresh_succeeded",
        "token_refresh_count", "auth_state_updated",
    ):
        if key in metadata:
            output[key] = metadata[key]

    destination = result_dir / "metrics-summary.json"
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=result_dir,
            prefix=".metrics-summary-rebuild-", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(json.dumps(output, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        temporary_path.chmod(0o600)
        os.replace(temporary_path, destination)
        temporary_path = None
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink()
            except OSError:
                pass
    return output


def _nonnegative_seconds(value, option_name):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise RunnerError(f"{option_name} must be a non-negative number") from None
    if not math.isfinite(seconds) or seconds < 0:
        raise RunnerError(f"{option_name} must be a non-negative number")
    return seconds


def read_summary_after_run(path, access_token):
    if not scrub_summary_file(path, access_token):
        return None
    return load_k6_summary(path)


def build_config(args, values, *, validate_ttl=True):
    token = values.get("ACCESS_TOKEN", "").strip()
    if not token:
        raise RunnerError("ACCESS_TOKEN is required in the B1 env file or process environment")
    if token.lower().startswith("bearer "):
        raise RunnerError("ACCESS_TOKEN must be the raw token without the Bearer prefix")
    try:
        base_url = validate_base_url(
            values.get("BASE_URL", ""),
            allow_prod=values.get("SRE_ALLOW_PROD", ""),
            expected_host=values.get("EXPECTED_HOST", ""),
        )
        profile = validate_system_profile(values.get("SRE_SYSTEM_PROFILE", ""))
        run_id = validate_run_id(args.run_id)
        if token in run_id:
            raise RunnerError("RUN_ID must not contain ACCESS_TOKEN")
        duration_seconds = parse_duration_seconds(args.duration, "DURATION")
        http_timeout = values.get("HTTP_TIMEOUT", "10s") or "10s"
        http_timeout_seconds = parse_duration_seconds(http_timeout, "HTTP_TIMEOUT")
        graceful_stop = values.get("GRACEFUL_STOP", "") or http_timeout
        graceful_seconds = parse_duration_seconds(graceful_stop, "GRACEFUL_STOP")
        token_margin = values.get("TOKEN_SAFETY_MARGIN", "60s") or "60s"
        token_margin_seconds = parse_duration_seconds(token_margin, "TOKEN_SAFETY_MARGIN")
        if validate_ttl:
            require_token_ttl(
                token,
                duration_seconds + graceful_seconds + 2 * http_timeout_seconds,
                token_margin_seconds,
            )
    except SreInputError as error:
        raise RunnerError(str(error)) from None
    email = values.get("SRE_TEST_USER_EMAIL", "").strip()
    if not email:
        raise RunnerError("SRE_TEST_USER_EMAIL is required")
    try:
        rate = int(args.rate)
    except (TypeError, ValueError):
        raise RunnerError("--rate must be a positive integer") from None
    if rate <= 0:
        raise RunnerError("--rate must be a positive integer")
    page_size = values.get("CHAT_PAGE_SIZE", "20") or "20"
    if page_size != "20":
        raise RunnerError("B1 capacity requires CHAT_PAGE_SIZE=20")
    config = {
        "BASE_URL": base_url,
        "SRE_ALLOW_PROD": values.get("SRE_ALLOW_PROD", ""),
        "EXPECTED_HOST": values.get("EXPECTED_HOST", ""),
        "ACCESS_TOKEN": token,
        "RUN_ID": run_id,
        "SRE_SYSTEM_PROFILE": profile,
        "SRE_TEST_USER_EMAIL": email,
        "RATE": str(rate),
        "DURATION": args.duration,
        "CHAT_PAGE_SIZE": page_size,
        "HTTP_TIMEOUT": http_timeout,
        "GRACEFUL_STOP": graceful_stop,
        "TOKEN_SAFETY_MARGIN": token_margin,
    }
    for optional in ("PRE_ALLOCATED_VUS", "MAX_VUS"):
        if values.get(optional):
            config[optional] = values[optional]
    if any(token in str(value) for key, value in config.items() if key != "ACCESS_TOKEN"):
        raise RunnerError("ACCESS_TOKEN must not be reused in non-secret configuration")
    return config, duration_seconds


def result_directory(run_id, results_root=RESULTS_ROOT):
    parent = Path(results_root)
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / run_id
    try:
        target.mkdir(mode=0o700, exist_ok=False)
    except FileExistsError:
        raise RunnerError(f"Result directory already exists: {target}") from None
    return target


def utc_now():
    return datetime.now(timezone.utc)


def stop_process(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def prepare_auth_for_run(
    args, values, env_values, runner_environment, *, now_epoch=None, refresh_client=None,
):
    state_path = normalized_auth_state_path(getattr(args, "auth_state_file", None))
    try:
        auth = resolve_auth_credentials(
            state_path,
            env_access=env_values.get("ACCESS_TOKEN", "").strip(),
            env_refresh=env_values.get("REFRESH_TOKEN", "").strip(),
            memory_access=runner_environment.get(CAMPAIGN_ACCESS_TOKEN_ENV, "").strip(),
        )
    except AuthStateError as error:
        raise RunnerError(str(error)) from None
    values["ACCESS_TOKEN"] = auth["access_token"]
    config, duration_seconds = build_config(args, values, validate_ttl=False)
    timeout_seconds = parse_duration_seconds(config["HTTP_TIMEOUT"], "HTTP_TIMEOUT")
    graceful_seconds = parse_duration_seconds(config["GRACEFUL_STOP"], "GRACEFUL_STOP")
    safety_margin_seconds = parse_duration_seconds(config["TOKEN_SAFETY_MARGIN"], "TOKEN_SAFETY_MARGIN")
    required_ttl_seconds = duration_seconds + graceful_seconds + 2 * timeout_seconds
    fixed_now = now_epoch is not None
    now_epoch = time.time() if now_epoch is None else now_epoch
    refresh_metadata = token_refresh_metadata(runner_environment)
    refresh_attempted = refresh_metadata["token_refresh_attempted"]
    refresh_succeeded = refresh_metadata["token_refresh_succeeded"]
    refresh_count = refresh_metadata["token_refresh_count"]
    auth_state_updated = auth["auth_state_updated"]
    auth_source = auth["auth_source"]
    if runner_environment.get(CAMPAIGN_ACCESS_TOKEN_ENV):
        auth_state_updated = (
            auth_state_updated
            or runner_environment.get("SRE_AUTH_STATE_UPDATED", "false").lower() == "true"
        )
    try:
        require_token_ttl(
            config["ACCESS_TOKEN"], required_ttl_seconds, safety_margin_seconds,
            now_epoch=now_epoch,
        )
    except SreInputError:
        refresh_attempted = True
        refresh_count += 1
        if not auth["refresh_token"]:
            raise RunnerError("TOKEN_REFRESH_FAILED: REFRESH_TOKEN is unavailable and access TTL is insufficient") from None
        refresh_client = refresh_auth_tokens if refresh_client is None else refresh_client
        try:
            new_access_token, new_refresh_token = refresh_client(
                config["BASE_URL"], auth["refresh_token"],
            )
            new_subject = validate_credentials(
                new_access_token, new_refresh_token, auth["subject"],
            )
            if new_subject != auth["subject"]:
                raise AuthStateError("refreshed access token subject changed")
            require_token_ttl(
                new_access_token, required_ttl_seconds, safety_margin_seconds,
                now_epoch=now_epoch if fixed_now else time.time(),
            )
        except Exception as error:
            raise RunnerError(f"TOKEN_REFRESH_FAILED: refresh rejected ({type(error).__name__})") from None
        try:
            persist_auth_state(
                new_access_token, new_refresh_token, auth["subject"], state_path,
            )
        except AuthStateError:
            raise RunnerError(
                "TOKEN_STATE_PERSIST_FAILED: rotated refresh credential may not be recoverable "
                "because the previous token may already be revoked"
            ) from None
        values["ACCESS_TOKEN"] = new_access_token
        config, _duration_seconds = build_config(args, values, validate_ttl=False)
        refresh_succeeded = True
        auth_state_updated = True
    else:
        config, _duration_seconds = build_config(args, values, validate_ttl=False)
    return config, {
        "token_refresh_attempted": refresh_attempted,
        "token_refresh_succeeded": refresh_succeeded,
        "token_refresh_count": refresh_count,
        "auth_source": auth_source,
        "auth_state_updated": auth_state_updated,
    }


def execute_run(args, *, process_env=None, route_detector=None, fetch_json=None,
                process_runner=None, popen_factory=None, binary_finder=None, refresh_client=None,
                clock=utc_now, sleep_fn=None, results_root=RESULTS_ROOT):
    if sleep_fn is None:
        import time
        sleep_fn = time.sleep
    settle_seconds = _nonnegative_seconds(
        getattr(args, "prometheus_settle_seconds", DEFAULT_PROMETHEUS_SETTLE_SECONDS),
        "--prometheus-settle-seconds",
    )
    before_padding_seconds = _nonnegative_seconds(
        getattr(args, "prometheus_before_padding_seconds", DEFAULT_PROMETHEUS_BEFORE_PADDING_SECONDS),
        "--prometheus-before-padding-seconds",
    )
    after_padding_seconds = _nonnegative_seconds(
        getattr(args, "prometheus_after_padding_seconds", DEFAULT_PROMETHEUS_AFTER_PADDING_SECONDS),
        "--prometheus-after-padding-seconds",
    )
    runner_environment = os.environ if process_env is None else process_env
    values = effective_values(args.env_file, runner_environment)
    env_values = parse_env_file(args.env_file)
    config, refresh_metadata = prepare_auth_for_run(
        args, values, env_values, runner_environment, refresh_client=refresh_client,
    )
    prometheus_url, prometheus_source, resolve_warning = resolve_prometheus_url(
        args.prometheus_url,
        values.get("PROMETHEUS_URL"),
        gateway_detector=route_detector,
    )
    if prometheus_url and config["ACCESS_TOKEN"] in prometheus_url:
        raise RunnerError("PROMETHEUS_URL must not contain ACCESS_TOKEN")
    prometheus_preflight_result = None
    prometheus_warning = resolve_warning
    if prometheus_url:
        try:
            prometheus_preflight_result = prometheus_preflight(prometheus_url, fetch_json)
        except Exception as error:
            prometheus_warning = f"Prometheus preflight failed ({type(error).__name__})"
    if prometheus_preflight_result is None and not args.allow_without_prometheus:
        raise RunnerError(
            (prometheus_warning or "Prometheus preflight unavailable")
            + "; refusing B1 load. Use --allow-without-prometheus only for an explicitly accepted unobserved smoke."
        )

    binary_finder = shutil.which if binary_finder is None else binary_finder
    k6_binary = binary_finder("k6")
    mpstat_binary = binary_finder("mpstat")
    if not k6_binary:
        raise RunnerError("k6 binary was not found on PATH")
    if not mpstat_binary:
        raise RunnerError("mpstat was not found; install sysstat and retry")

    result_dir = result_directory(config["RUN_ID"], results_root)
    summary_path = result_dir / "k6-summary.json"
    k6_log_path = result_dir / "k6.log"
    mpstat_path = result_dir / "mpstat.txt"
    prom_raw_path = result_dir / "prometheus-raw.json"
    metrics_summary_path = result_dir / "metrics-summary.json"
    metadata_path = result_dir / "metadata.json"

    parent_for_k6 = os.environ if process_env is None else process_env
    child_env = build_k6_environment(config, parent_for_k6)
    raw_path = result_dir / "k6-raw.jsonl" if getattr(args, "raw_output", False) else None
    command = build_k6_command(k6_binary, summary_path, raw_path)
    mpstat_file = mpstat_path.open("x", encoding="utf-8")
    mpstat_process = None
    started = None
    ended = None
    k6_exit = 127
    launch_error = None
    summary_exists = False
    try:
        safe_mpstat_env = {key: parent_for_k6[key] for key in SAFE_PARENT_ENV_KEYS if key in parent_for_k6}
        popen_factory = subprocess.Popen if popen_factory is None else popen_factory
        mpstat_process = popen_factory(
            [mpstat_binary, "1"], stdout=mpstat_file, stderr=subprocess.STDOUT,
            env=safe_mpstat_env,
        )
        started = clock()
        k6_exit, launch_error, summary_exists = run_k6(
            command, child_env, summary_path, k6_log_path,
            config["ACCESS_TOKEN"], process_runner=process_runner,
        )
    except Exception as error:
        launch_error = f"experiment launch failed ({type(error).__name__})"
        k6_exit = 127
        if not k6_log_path.exists():
            k6_log_path.write_text(launch_error + "\n", encoding="utf-8")
            k6_log_path.chmod(0o600)
    finally:
        ended = clock()
        try:
            stop_process(mpstat_process)
        except Exception:
            pass
        mpstat_file.close()

    summary = read_summary_after_run(summary_path, config["ACCESS_TOKEN"]) if summary_exists else None
    if summary is None:
        write_json_artifact(
            summary_path,
            {"status": "UNAVAILABLE", "reason": "k6 summary export was not produced or was invalid"},
            config["ACCESS_TOKEN"],
        )
    prom_collection = {
        "raw": {
            "status": "UNAVAILABLE",
            "warning": prometheus_warning or "Prometheus preflight unavailable; collection skipped",
            "queries": [],
        },
        "summary": {"status": "UNAVAILABLE", "metrics": {}, "failed_queries": []},
    }
    if prometheus_preflight_result is not None and prometheus_url and started and ended:
        try:
            # Ensure the post-workload query padding has elapsed before collection.
            effective_settle_seconds = max(settle_seconds, after_padding_seconds)
            sleep_fn(effective_settle_seconds)
            prom_collection = collect_prometheus(
                prometheus_url,
                started.timestamp(),
                ended.timestamp(),
                step=args.prometheus_step,
                fetch_json=fetch_json,
                before_padding_seconds=before_padding_seconds,
                after_padding_seconds=after_padding_seconds,
            )
        except Exception as error:
            prom_collection = {
                "raw": {"status": "UNAVAILABLE", "error_type": type(error).__name__, "queries": []},
                "summary": {"status": "UNAVAILABLE", "metrics": {}, "failed_queries": []},
            }

    prom_status = prom_collection["summary"]["status"]
    if prom_status != "AVAILABLE" and not prometheus_warning:
        prometheus_warning = f"Prometheus metric collection is {prom_status}"
    run_status, stop_reasons, k6_summary = classify_run(summary, k6_exit, prom_status)
    if launch_error:
        stop_reasons = ["K6_LAUNCH_FAILED"] + stop_reasons
        run_status = "INVALID"
    start_text = started.isoformat() if started else None
    end_text = ended.isoformat() if ended else None
    metadata = {
        "schema_version": 1,
        "experiment": "B1 authenticated Chat-list workload capacity",
        "run_id": config["RUN_ID"],
        "system_profile": config["SRE_SYSTEM_PROFILE"],
        "target_host": urlsplit(config["BASE_URL"]).hostname,
        "rate": int(config["RATE"]),
        "duration": config["DURATION"],
        "start_utc": start_text,
        "end_utc": end_text,
        "k6_exit_code": k6_exit,
        "prometheus": {
            "status": prom_status,
            "url_source": prometheus_source,
            "base_url": prometheus_url,
            "preflight": prometheus_preflight_result,
            "warning": prometheus_warning,
            "settle_seconds": max(settle_seconds, after_padding_seconds),
            "before_padding_seconds": before_padding_seconds,
            "after_padding_seconds": after_padding_seconds,
        },
        "run_status": run_status,
        "stop_reasons": stop_reasons,
        "k6_launch_error_type": "RunnerError" if launch_error else None,
        **refresh_metadata,
    }
    metrics_summary = {
        "schema_version": 1,
        "run_id": config["RUN_ID"],
        "system_profile": config["SRE_SYSTEM_PROFILE"],
        "rate": int(config["RATE"]),
        "duration": config["DURATION"],
        "start_utc": start_text,
        "end_utc": end_text,
        "run_status": run_status,
        "stop_reasons": stop_reasons,
        "k6": k6_summary,
        "prometheus": prom_collection["summary"],
        **refresh_metadata,
    }
    write_json_artifact(prom_raw_path, prom_collection["raw"], config["ACCESS_TOKEN"])
    write_json_artifact(metrics_summary_path, metrics_summary, config["ACCESS_TOKEN"])
    write_json_artifact(metadata_path, metadata, config["ACCESS_TOKEN"])
    print(redact_secret(f"B1 run {config['RUN_ID']}: {run_status}; artifacts: {result_dir}", config["ACCESS_TOKEN"]))
    if prometheus_warning:
        print("WARNING: " + redact_secret(prometheus_warning, config["ACCESS_TOKEN"]), file=sys.stderr)
    if run_status == "PASS":
        return 0
    return 2 if run_status == "INVALID" else 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run one guarded Backend B1 capacity rate.")
    parser.add_argument("--env-file", required=True, help="B1 local env file (ACCESS_TOKEN is never logged)")
    parser.add_argument("--rate", required=True, help="offered load in requests per second")
    parser.add_argument("--duration", required=True, help="k6 duration, e.g. 60s or 3m")
    parser.add_argument("--run-id", required=True)
    parser.add_argument(
        "--auth-state-file", default=str(normalized_auth_state_path()),
        help="private persistent B1 auth state (default: ~/.local/state/saddallar-sre/b1-auth.json)",
    )
    parser.add_argument("--prometheus-url", help="Prometheus base URL; overrides PROMETHEUS_URL and WSL detection")
    parser.add_argument("--prometheus-step", default=DEFAULT_PROMETHEUS_STEP)
    parser.add_argument(
        "--prometheus-settle-seconds", type=float, default=DEFAULT_PROMETHEUS_SETTLE_SECONDS,
        help="wait after workload and mpstat stop before Prometheus collection",
    )
    parser.add_argument(
        "--prometheus-before-padding-seconds", type=float,
        default=DEFAULT_PROMETHEUS_BEFORE_PADDING_SECONDS,
        help="query_range padding before the workload window",
    )
    parser.add_argument(
        "--prometheus-after-padding-seconds", type=float,
        default=DEFAULT_PROMETHEUS_AFTER_PADDING_SECONDS,
        help="query_range padding after the workload window",
    )
    parser.add_argument(
        "--raw-output", action="store_true",
        help="also write per-request k6 samples to <result_dir>/k6-raw.jsonl (large file)",
    )
    parser.add_argument(
        "--allow-without-prometheus", action="store_true",
        help="explicitly allow load after failed/unavailable Prometheus preflight; result remains INVALID",
    )
    return parser.parse_args(argv)


def main(argv=None):
    token = ""
    try:
        args = parse_args(argv)
        try:
            token = effective_values(args.env_file).get("ACCESS_TOKEN", "")
        except Exception:
            token = ""
        return execute_run(args)
    except (RunnerError, SreInputError) as error:
        print("ERROR: " + redact_secret(str(error), token), file=sys.stderr)
        return 2
    except Exception as error:
        print(f"ERROR: unexpected runner failure ({type(error).__name__})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
