#!/usr/bin/env python3
"""Open-loop continuous Chat writes and authenticated API readback snapshot."""

import argparse
import csv
import json
import math
import os
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request

from b1_auth_state import (
    AuthStateError,
    default_auth_state_path,
    ensure_fresh_access_token,
    load_auth_state,
    normalized_auth_state_path,
    resolve_auth_credentials,
)
from sre_api import ApiError, BackendApi
from sre_safety import (
    SreInputError,
    parse_duration_seconds,
    required_env,
    validate_run_id,
    validate_system_profile,
)


# DB-SWITCH keeps its own OAuth token chain; it must never touch the B1 state.
DBSWITCH_STATE_RELATIVE_PATH = Path(".local/state/saddallar-sre/dbswitch-auth.json")


def dbswitch_auth_state_path(path=None):
    candidate = path or os.environ.get("DBSWITCH_AUTH_STATE_FILE", "").strip() or str(
        Path.home() / DBSWITCH_STATE_RELATIVE_PATH
    )
    state_path = normalized_auth_state_path(candidate)
    if state_path == normalized_auth_state_path(default_auth_state_path()):
        raise SreInputError("Refusing to use the B1 auth state for DB-SWITCH; use dbswitch-auth.json")
    return state_path


def dbswitch_access_token(args, required_seconds):
    """Fresh DB-SWITCH access token from the private state, refreshed if the TTL is short."""
    base_url = required_env("BASE_URL")
    try:
        token, source, refreshed = ensure_fresh_access_token(
            base_url,
            dbswitch_auth_state_path(args.auth_state_file),
            required_seconds,
            env_access=os.environ.get("ACCESS_TOKEN", "").strip(),
            env_refresh=os.environ.get("REFRESH_TOKEN", "").strip(),
        )
    except AuthStateError as error:
        raise SreInputError(str(error)) from None
    print(f"DB-SWITCH auth: source={source} refreshed={refreshed}")
    return token


CSV_FIELDS = [
    "run_id",
    "system_profile",
    "mode",
    "planned_request_count",
    "write_rate",
    "request_id",
    "marker",
    "intended_send_ts",
    "actual_send_ts",
    "completion_ts",
    "scheduling_delay_ms",
    "http_status",
    "latency_ms",
    "response_chat_id",
    "response_chat_title",
    "response_date_header",
    "error_classification",
    "client_exception_type",
]


def utc_iso(epoch_seconds):
    return datetime.fromtimestamp(epoch_seconds, timezone.utc).isoformat(timespec="milliseconds")


def minimum_in_flight(rate, timeout_seconds):
    return max(1, math.ceil(rate * timeout_seconds))


def default_worker_count(rate, timeout_seconds):
    return max(1, math.ceil(rate * timeout_seconds * 2))


def build_marker(run_id, sequence):
    marker = f"[SW:{run_id}:{sequence:06d}]"
    if len(marker) > 50:
        raise SreInputError("Generated Chat marker exceeds the 50-character title limit")
    return marker


def scheduling_delay_ms(intended_send, actual_send):
    return round((actual_send.timestamp() - intended_send.timestamp()) * 1000, 3)


def classify_http_result(
    status, *, timeout=False, transport=False, client_exception=False, response_mismatch=False
):
    if timeout:
        return "TIMEOUT"
    if transport:
        return "NETWORK_TRANSPORT"
    if client_exception:
        return "CLIENT_EXCEPTION"
    if status in (401, 403):
        return "AUTH_INVALID"
    if status == 429:
        return "OTHER_4XX"
    if 400 <= status < 500:
        return "OTHER_4XX"
    if 500 <= status < 600:
        return "HTTP_5XX"
    if 200 <= status < 300 and response_mismatch:
        return "RESPONSE_MISMATCH"
    if 200 <= status < 300:
        return "HTTP_2XX"
    return "OTHER_HTTP_STATUS"


def run_open_loop(
    rate, duration_seconds, send_request, *, max_in_flight, sleep=time.sleep, clock=time.monotonic, on_start=None,
):
    """Dispatch by scheduled slots; request completion never gates later slots."""
    if rate <= 0 or duration_seconds <= 0 or max_in_flight < 1:
        raise ValueError("rate, duration, and max_in_flight must be positive")
    start_mono = clock()
    start_wall = datetime.now(timezone.utc)
    if on_start is not None:
        on_start(start_mono, start_wall)
    request_count = math.ceil(rate * duration_seconds)
    rows = []
    rows_lock = threading.Lock()

    def collect(future):
        row = future.result()
        with rows_lock:
            rows.append(row)

    with ThreadPoolExecutor(max_workers=max_in_flight, thread_name_prefix="sre-writer") as executor:
        futures = []
        for zero_index in range(request_count):
            offset = zero_index / rate
            wait_seconds = start_mono + offset - clock()
            if wait_seconds > 0:
                sleep(wait_seconds)
            intended = start_wall + timedelta(seconds=offset)
            future = executor.submit(send_request, zero_index + 1, intended)
            future.add_done_callback(collect)
            futures.append(future)
        for future in futures:
            future.result()

    rows.sort(key=lambda row: row.get("request_id", ""))
    return rows


class ChatWriter:
    def __init__(self, api, run_id, profile, mode, timeout_seconds, write_rate, planned_count):
        self.api = api
        self.run_id = run_id
        self.profile = profile
        self.mode = mode
        self.timeout_seconds = timeout_seconds
        self.write_rate = write_rate
        self.planned_count = planned_count
        self.opener = api.opener  # Redirects are refused; urllib has no retry adapter enabled.
        # (monotonic, wall) origin of the open-loop schedule. Scheduling delay is
        # measured on the monotonic clock: the WSL wall clock is slewed by time sync
        # and drifted ~10 ms behind monotonic over 3 min, producing negative delays.
        self.origin = None

    def set_origin(self, start_mono, start_wall):
        self.origin = (start_mono, start_wall)

    def delay_ms(self, intended_send, actual_send, actual_mono):
        if self.origin is None or actual_mono is None:
            return scheduling_delay_ms(intended_send, actual_send)
        start_mono, start_wall = self.origin
        intended_mono = start_mono + (intended_send - start_wall).total_seconds()
        return round((actual_mono - intended_mono) * 1000, 3)

    def exception_row(self, sequence, intended_send, error, *, actual_send=None, started=None):
        completion = datetime.now(timezone.utc)
        return {
            "run_id": self.run_id,
            "system_profile": self.profile,
            "mode": self.mode,
            "planned_request_count": self.planned_count,
            "write_rate": self.write_rate,
            "request_id": f"{self.run_id}:{sequence:06d}",
            "marker": build_marker(self.run_id, sequence),
            "intended_send_ts": intended_send.isoformat(timespec="milliseconds"),
            "actual_send_ts": actual_send.isoformat(timespec="milliseconds") if actual_send else "",
            "completion_ts": completion.isoformat(timespec="milliseconds"),
            "scheduling_delay_ms": scheduling_delay_ms(intended_send, actual_send) if actual_send else "",
            "http_status": 0,
            "latency_ms": round((time.monotonic() - started) * 1000, 3) if started else "",
            "response_chat_id": "",
            "response_chat_title": "",
            "response_date_header": "",
            "error_classification": "CLIENT_EXCEPTION",
            "client_exception_type": type(error).__name__,
        }

    def request(self, sequence, intended_send):
        request_id = f"{self.run_id}:{sequence:06d}"
        marker = build_marker(self.run_id, sequence)

        status = 0
        date_header = ""
        response_chat_id = ""
        response_chat_title = ""
        timeout = False
        transport = False
        client_exception = False
        exception_type = ""
        response_mismatch = False
        actual_send = None
        started = None
        actual_mono = None
        try:
            encoded = json.dumps({"message": marker}).encode("utf-8")
            request = Request(
                self.api.base_url + "/api/v1/chats",
                data=encoded,
                headers={
                    "Accept": "application/json",
                    "Authorization": f"Bearer {self.api.access_token}",
                    "Content-Type": "application/json",
                    "X-SRE-Run-Id": self.run_id,
                    "X-SRE-Request-Id": request_id,
                },
                method="POST",
            )
            actual_send = datetime.now(timezone.utc)
            started = time.monotonic()
            actual_mono = started
            with self.opener.open(request, timeout=self.timeout_seconds) as response:
                status = response.getcode()
                date_header = response.headers.get("Date", "")
                body = response.read()
            if 200 <= status < 300:
                try:
                    payload = json.loads(body.decode("utf-8"))
                    data = payload.get("data") if isinstance(payload, dict) else None
                    if isinstance(data, dict):
                        response_chat_id = data.get("chatId", "")
                        response_chat_title = data.get("chatTitle", "")
                    if not (
                        isinstance(payload, dict)
                        and payload.get("success") is True
                        and isinstance(response_chat_id, int)
                        and not isinstance(response_chat_id, bool)
                        and response_chat_title == marker
                    ):
                        response_mismatch = True
                except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                    response_mismatch = True
        except HTTPError as error:
            status = error.code
            date_header = error.headers.get("Date", "") if error.headers else ""
            error.close()
        except (TimeoutError, socket.timeout):
            timeout = True
        except URLError as error:
            if isinstance(error.reason, (TimeoutError, socket.timeout)):
                timeout = True
            else:
                transport = True
        except OSError as error:
            if isinstance(error, (TimeoutError, socket.timeout)):
                timeout = True
            else:
                transport = True
        except Exception as error:
            client_exception = True
            exception_type = type(error).__name__

        completion = datetime.now(timezone.utc)
        classification = classify_http_result(
            status,
            timeout=timeout,
            transport=transport,
            client_exception=client_exception,
            response_mismatch=response_mismatch,
        )
        return {
            "run_id": self.run_id,
            "system_profile": self.profile,
            "mode": self.mode,
            "planned_request_count": self.planned_count,
            "write_rate": self.write_rate,
            "request_id": request_id,
            "marker": marker,
            "intended_send_ts": intended_send.isoformat(timespec="milliseconds"),
            "actual_send_ts": actual_send.isoformat(timespec="milliseconds") if actual_send else "",
            "completion_ts": completion.isoformat(timespec="milliseconds"),
            "scheduling_delay_ms": self.delay_ms(intended_send, actual_send, actual_mono) if actual_send else "",
            "http_status": status,
            "latency_ms": round((time.monotonic() - started) * 1000, 3) if started else "",
            "response_chat_id": response_chat_id,
            "response_chat_title": response_chat_title,
            "response_date_header": date_header,
            "error_classification": classification,
            "client_exception_type": exception_type,
        }


def required_positive_number(name):
    raw = required_env(name)
    try:
        value = float(raw)
    except ValueError as error:
        raise SreInputError(f"{name} must be a positive number") from error
    if not math.isfinite(value) or value <= 0:
        raise SreInputError(f"{name} must be a positive number")
    return value


def write_run(args):
    run_id = validate_run_id(compact=True)
    profile = validate_system_profile()
    rate = required_positive_number("WRITE_RATE")
    duration = parse_duration_seconds(required_env("WRITE_DURATION"), "WRITE_DURATION")
    timeout_seconds = parse_duration_seconds(required_env("HTTP_TIMEOUT"), "HTTP_TIMEOUT")
    safety_margin = parse_duration_seconds(
        os.environ.get("TOKEN_SAFETY_MARGIN", "60s"), "TOKEN_SAFETY_MARGIN"
    )
    # Refresh (if needed) before the run; the writer itself never refreshes mid-run.
    token = dbswitch_access_token(args, duration + timeout_seconds + safety_margin)

    minimum_workers = minimum_in_flight(rate, timeout_seconds)
    default_workers = default_worker_count(rate, timeout_seconds)
    raw_workers = os.environ.get("MAX_IN_FLIGHT", "").strip()
    if raw_workers:
        try:
            max_in_flight = int(raw_workers)
        except ValueError as error:
            raise SreInputError("MAX_IN_FLIGHT must be a positive integer") from error
        if max_in_flight < minimum_workers:
            raise SreInputError("MAX_IN_FLIGHT must be at least ceil(WRITE_RATE x HTTP_TIMEOUT)")
    else:
        max_in_flight = default_workers

    api = BackendApi(timeout_seconds=timeout_seconds, access_token=token)
    api.verify_test_user()
    if any(chat.get("chatTitle", "").startswith("[SRE-B1-SEED]") for chat in api.list_all_chats()):
        raise SreInputError("Refusing DB-SWITCH writer: this account contains the B1 seed fixture")
    planned_count = math.ceil(rate * duration)
    writer = ChatWriter(api, run_id, profile, args.mode, timeout_seconds, rate, planned_count)
    output = Path(args.output or f"tests/sre/results/{run_id}/writer-{args.mode}.csv")
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        stream = output.open("x", newline="", encoding="utf-8")
    except FileExistsError:
        raise SreInputError("Output file already exists; choose a new run ID or output path") from None

    with stream:
        csv_writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
        csv_writer.writeheader()
        stream.flush()
        write_lock = threading.Lock()

        def send_and_persist(sequence, intended):
            try:
                row = writer.request(sequence, intended)
            except Exception as error:
                row = writer.exception_row(sequence, intended, error)
            with write_lock:
                csv_writer.writerow(row)
                stream.flush()
            return row

        rows = run_open_loop(
            rate,
            duration,
            send_and_persist,
            max_in_flight=max_in_flight,
            on_start=writer.set_origin,
        )

    max_delay = max(
        (float(row["scheduling_delay_ms"]) for row in rows if row.get("scheduling_delay_ms") not in (None, "")),
        default=0.0,
    )
    print(f"Writer complete: {len(rows)} scheduled requests; output={output}")
    print(f"Planned request count={planned_count}; in-flight workers={max_in_flight}; max scheduling_delay_ms={max_delay:.3f}")
    print(f"Mode={args.mode}; profile={profile}")
    return 0


def write_readback_snapshot(args):
    run_id = validate_run_id(compact=True)
    profile = validate_system_profile()
    timeout_seconds = parse_duration_seconds(required_env("HTTP_TIMEOUT"), "HTTP_TIMEOUT")
    token = dbswitch_access_token(args, timeout_seconds * 3 + 60)

    api = BackendApi(timeout_seconds=timeout_seconds, access_token=token)
    api.verify_test_user()
    chats = api.list_all_chats()
    output = Path(args.output or f"tests/sre/results/{run_id}/readback.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    artifact = {
        "schema_version": 1,
        "run_id": run_id,
        "system_profile": profile,
        "mode": args.mode,
        "captured_at_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "readback_source": "authenticated GET /api/v1/chats (active Chat application read path)",
        "chats": chats,
    }
    try:
        with output.open("x", encoding="utf-8") as stream:
            json.dump(artifact, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    except FileExistsError:
        raise SreInputError("Output file already exists; choose a new run ID or output path") from None
    print(f"API readback snapshot complete: {len(chats)} active Chats; output={output}")
    return 0


def bootstrap_auth(args):
    """One-time: store ACCESS_TOKEN/REFRESH_TOKEN from the environment. No network."""
    state_path = dbswitch_auth_state_path(args.auth_state_file)
    try:
        if load_auth_state(state_path) is not None:
            print("DB-SWITCH auth state is already initialized; it was left unchanged.")
            return 0
        access = os.environ.get("ACCESS_TOKEN", "").strip()
        refresh = os.environ.get("REFRESH_TOKEN", "").strip()
        if not access or not refresh:
            raise SreInputError("ACCESS_TOKEN and REFRESH_TOKEN are required for the initial bootstrap")
        resolve_auth_credentials(state_path, env_access=access, env_refresh=refresh)
    except AuthStateError as error:
        raise SreInputError(str(error)) from None
    print(f"DB-SWITCH auth state initialized at {state_path} (0600); no credential values were printed.")
    return 0


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    boot = commands.add_parser("bootstrap", help="store the DB-SWITCH OAuth tokens in the private auth state")
    boot.add_argument("--auth-state-file", help="default: ~/.local/state/saddallar-sre/dbswitch-auth.json")
    run = commands.add_parser("run", help="run a continuous open-loop Chat writer")
    run.add_argument("--auth-state-file", help="default: ~/.local/state/saddallar-sre/dbswitch-auth.json")
    run.add_argument("--mode", choices=("control", "switchover"), required=True)
    run.add_argument("--output", help="CSV output path; defaults below tests/sre/results/RUN_ID")
    snapshot = commands.add_parser("snapshot", help="save all active Chats from the authenticated API read path")
    snapshot.add_argument("--mode", choices=("control", "switchover"), required=True)
    snapshot.add_argument("--auth-state-file", help="default: ~/.local/state/saddallar-sre/dbswitch-auth.json")
    snapshot.add_argument("--output", help="JSON output path; defaults below tests/sre/results/RUN_ID")
    args = parser.parse_args()
    try:
        if args.command == "bootstrap":
            return bootstrap_auth(args)
        return write_run(args) if args.command == "run" else write_readback_snapshot(args)
    except (ApiError, SreInputError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(cli())
