#!/usr/bin/env python3
"""Closed-loop E1 integration load harness for Saddallar.

Workload:
  Backend POST message -> outbox/Kafka -> agent-worker -> LLM mock -> MCP mock
  -> ai.chat.events -> Backend -> Redis notification -> SSE terminal event.

Each synthetic job uses a fresh chat so the one-active-AI-job-per-chat invariant does
not cap the requested concurrency. The harness uses the existing private B1 auth
state and never writes credentials into result files.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from b1_auth_state import (  # noqa: E402
    AuthStateError,
    decode_jwt_identity,
    normalized_auth_state_path,
    persist_auth_state,
    refresh_auth_tokens,
    resolve_auth_credentials,
    validate_credentials,
)
from sre_safety import SreInputError, validate_base_url  # noqa: E402

TERMINAL_EVENTS = {
    "AI_JOB_COMPLETED",
    "AI_JOB_FAILED",
    "AI_JOB_TIMED_OUT",
    "AI_JOB_CANCELLED",
}
SUCCESS_EVENT = "AI_JOB_COMPLETED"
STARTED_EVENT = "AI_JOB_STARTED"
DEFAULT_LEVELS = "3,6,12,24,48"
DEFAULT_MESSAGE = "삼성전자 현재가 알려줘"
DEFAULT_SSE_EVENT = "ai-chat-event"


class HarnessError(RuntimeError):
    pass


class NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        raise HarnessError(f"env file not found: {path}")
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            raise HarnessError(f"invalid env line {line_no}: expected KEY=VALUE")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key] = value
    return values


def parse_levels(raw: str) -> list[int]:
    levels: list[int] = []
    seen: set[int] = set()
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            value = int(item)
        except ValueError as error:
            raise HarnessError("--levels must be comma-separated positive integers") from error
        if value <= 0:
            raise HarnessError("--levels must contain positive integers")
        if value not in seen:
            levels.append(value)
            seen.add(value)
    if not levels:
        raise HarnessError("at least one concurrency level is required")
    return levels


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def latency_summary(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"p50_ms": None, "p95_ms": None, "p99_ms": None, "max_ms": None}
    return {
        "p50_ms": percentile(values, 0.50),
        "p95_ms": percentile(values, 0.95),
        "p99_ms": percentile(values, 0.99),
        "max_ms": max(values),
    }


class BackendClient:
    def __init__(self, base_url: str, access_token: str, timeout: float):
        self.base_url = base_url.rstrip("/")
        self.access_token = access_token
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}), NoRedirectHandler())

    def request(self, method: str, path: str, expected: int, payload: Any = None):
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        }
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                status = response.getcode()
                raw = response.read()
        except HTTPError as error:
            raise HarnessError(f"{method} {path} returned HTTP {error.code}") from None
        except (URLError, TimeoutError, OSError) as error:
            raise HarnessError(f"{method} {path} failed ({type(error).__name__})") from None
        if status != expected:
            raise HarnessError(f"{method} {path} returned HTTP {status}, expected {expected}")
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HarnessError(f"{method} {path} returned invalid JSON") from None

    @staticmethod
    def unwrap(payload: Any, path: str) -> dict[str, Any]:
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise HarnessError(f"{path} did not return a successful API envelope")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise HarnessError(f"{path} returned an unexpected data shape")
        return data

    def verify_user(self, expected_email: str):
        payload = self.request("GET", "/api/v1/users/me", 200)
        data = self.unwrap(payload, "/api/v1/users/me")
        email = data.get("email")
        if not isinstance(email, str) or email.casefold() != expected_email.casefold():
            raise HarnessError("authenticated user does not match SRE_TEST_USER_EMAIL")

    def create_chat(self, title: str) -> int:
        payload = self.request("POST", "/api/v1/chats", 201, {"message": title})
        data = self.unwrap(payload, "/api/v1/chats")
        chat_id = data.get("chatId")
        if isinstance(chat_id, bool) or not isinstance(chat_id, int):
            raise HarnessError("chat creation returned an invalid chatId")
        return chat_id

    def send_message(self, chat_id: int, content: str) -> int:
        path = f"/api/v1/chats/{chat_id}/messages"
        payload = self.request("POST", path, 202, {"content": content})
        data = self.unwrap(payload, path)
        message_id = data.get("messageId")
        if isinstance(message_id, bool) or not isinstance(message_id, int):
            raise HarnessError("message send returned an invalid messageId")
        return message_id

    def delete_chat(self, chat_id: int):
        self.request("DELETE", f"/api/v1/chats/{chat_id}", 204)


@dataclass
class JobState:
    ordinal: int
    chat_id: int
    started_at_utc: str | None = None
    started_mono: float | None = None
    accepted_at_utc: str | None = None
    accepted_mono: float | None = None
    terminal_at_utc: str | None = None
    terminal_mono: float | None = None
    # SSE receive time of AI_JOB_STARTED (worker start + event return path).
    worker_started_at_utc: str | None = None
    worker_started_mono: float | None = None
    user_message_id: int | None = None
    ai_job_id: int | None = None
    execution_id: str | None = None
    terminal_event: str | None = None
    job_status: str | None = None
    terminal_code: str | None = None
    submit_error: str | None = None
    timed_out: bool = False
    # Terminal event observed only after the job had already timed out.
    late_terminal: bool = False
    tool_started: int = 0
    tool_completed: int = 0
    tool_failed: int = 0
    done: threading.Event = field(default_factory=threading.Event, repr=False)

    def acceptance_ms(self) -> float | None:
        if self.started_mono is None or self.accepted_mono is None:
            return None
        return (self.accepted_mono - self.started_mono) * 1000

    def e2e_ms(self) -> float | None:
        if self.started_mono is None or self.terminal_mono is None:
            return None
        return (self.terminal_mono - self.started_mono) * 1000

    def queue_wait_ms(self) -> float | None:
        """POST start -> AI_JOB_STARTED observed: Backend, outbox relay and Kafka wait."""
        if self.started_mono is None or self.worker_started_mono is None:
            return None
        return (self.worker_started_mono - self.started_mono) * 1000

    def processing_ms(self) -> float | None:
        """AI_JOB_STARTED observed -> terminal observed: worker, LLM and MCP work."""
        if self.worker_started_mono is None or self.terminal_mono is None:
            return None
        return (self.terminal_mono - self.worker_started_mono) * 1000


class SseListener:
    def __init__(self, base_url: str, access_token: str, expected_event: str, event_path: Path):
        self.url = base_url.rstrip("/") + "/api/v1/sse/subscribe"
        self.access_token = access_token
        self.expected_event = expected_event
        self.event_path = event_path
        self.ready = threading.Event()
        self.stopping = threading.Event()
        self.broken = threading.Event()
        self.error: str | None = None
        self.thread: threading.Thread | None = None
        self.response = None
        self.states: dict[int, JobState] = {}
        self.states_lock = threading.Lock()
        self.events_lock = threading.Lock()
        self.event_counts: dict[str, int] = {}

    def register(self, state: JobState):
        with self.states_lock:
            self.states[state.chat_id] = state

    def start(self, timeout: float = 15.0):
        self.thread = threading.Thread(target=self._run, name="e1-sse-listener", daemon=True)
        self.thread.start()
        if not self.ready.wait(timeout):
            raise HarnessError(f"SSE subscription did not become ready within {timeout:.0f}s")
        if self.broken.is_set():
            raise HarnessError(f"SSE subscription failed: {self.error or 'unknown error'}")

    def stop(self):
        self.stopping.set()
        response = self.response
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        if self.thread is not None:
            self.thread.join(timeout=3)

    def _run(self):
        request = Request(
            self.url,
            headers={
                "Accept": "text/event-stream",
                "Cache-Control": "no-cache",
                "Authorization": f"Bearer {self.access_token}",
            },
            method="GET",
        )
        opener = build_opener(ProxyHandler({}), NoRedirectHandler())
        try:
            self.event_path.parent.mkdir(parents=True, exist_ok=True)
            with opener.open(request, timeout=60) as response, self.event_path.open("a", encoding="utf-8") as event_file:
                self.response = response
                content_type = response.headers.get("Content-Type", "")
                if response.getcode() != 200 or "text/event-stream" not in content_type:
                    raise HarnessError("SSE endpoint did not return text/event-stream")
                self.ready.set()
                self._consume(response, event_file)
                if not self.stopping.is_set():
                    raise HarnessError("SSE stream ended by server")
        except Exception as error:
            if not self.stopping.is_set():
                self.error = f"{type(error).__name__}: {error}"
                self.broken.set()
                self.ready.set()
        finally:
            self.response = None

    def _consume(self, response, event_file):
        event_name = None
        event_id = None
        data_lines: list[str] = []
        for raw in response:
            if self.stopping.is_set():
                return
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if line == "":
                if event_name is not None or data_lines:
                    data = "\n".join(data_lines)
                    self._dispatch(event_name, event_id, data, event_file)
                event_name = None
                event_id = None
                data_lines = []
                continue
            if line.startswith(":"):
                continue
            field, sep, value = line.partition(":")
            if sep and value.startswith(" "):
                value = value[1:]
            if field == "event":
                event_name = value
            elif field == "id":
                event_id = value
            elif field == "data":
                data_lines.append(value)

    def _dispatch(self, event_name: str | None, event_id: str | None, data: str, event_file):
        record: dict[str, Any] = {
            "receivedAtUtc": iso_utc(),
            "event": event_name,
            "id": event_id,
        }
        try:
            parsed = json.loads(data) if data else None
            record["data"] = parsed
        except json.JSONDecodeError:
            record["data"] = None
            record["invalidJson"] = True
        event_file.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        event_file.flush()

        if not isinstance(record.get("data"), dict):
            return
        payload = record["data"]
        event_type = payload.get("eventType")
        if isinstance(event_type, str):
            with self.events_lock:
                self.event_counts[event_type] = self.event_counts.get(event_type, 0) + 1
        if event_name != self.expected_event:
            return
        chat_id = payload.get("chatId")
        if isinstance(chat_id, bool) or not isinstance(chat_id, int):
            return
        with self.states_lock:
            state = self.states.get(chat_id)
        if state is None:
            return

        ai_job_id = payload.get("aiJobId")
        if isinstance(ai_job_id, int) and not isinstance(ai_job_id, bool):
            state.ai_job_id = ai_job_id
        execution_id = payload.get("executionId")
        if isinstance(execution_id, str):
            state.execution_id = execution_id

        if event_type == STARTED_EVENT and state.worker_started_mono is None:
            state.worker_started_at_utc = iso_utc()
            state.worker_started_mono = time.perf_counter()
        elif event_type == "AI_TOOL_STARTED":
            state.tool_started += 1
        elif event_type == "AI_TOOL_COMPLETED":
            state.tool_completed += 1
        elif event_type == "AI_TOOL_FAILED":
            state.tool_failed += 1

        if event_type in TERMINAL_EVENTS and state.terminal_event is None:
            state.late_terminal = state.timed_out
            state.terminal_event = event_type
            status = payload.get("jobStatus")
            state.job_status = status if isinstance(status, str) else None
            code = payload.get("terminalCode")
            state.terminal_code = code if isinstance(code, str) else None
            state.terminal_at_utc = iso_utc()
            state.terminal_mono = time.perf_counter()
            state.done.set()


@dataclass
class StageResult:
    concurrency: int
    metrics: dict[str, Any]
    directory: Path


def write_jobs_csv(path: Path, states: list[JobState]):
    fieldnames = [
        "ordinal", "chat_id", "user_message_id", "ai_job_id", "execution_id",
        "started_at_utc", "accepted_at_utc", "terminal_at_utc",
        "worker_started_at_utc", "acceptance_ms", "queue_wait_ms", "processing_ms", "e2e_ms",
        "terminal_event", "job_status", "terminal_code",
        "submit_error", "timed_out", "late_terminal",
        "tool_started", "tool_completed", "tool_failed",
    ]
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        for state in states:
            writer.writerow({
                "ordinal": state.ordinal,
                "chat_id": state.chat_id,
                "user_message_id": state.user_message_id,
                "ai_job_id": state.ai_job_id,
                "execution_id": state.execution_id,
                "started_at_utc": state.started_at_utc,
                "accepted_at_utc": state.accepted_at_utc,
                "terminal_at_utc": state.terminal_at_utc,
                "worker_started_at_utc": state.worker_started_at_utc,
                "acceptance_ms": state.acceptance_ms(),
                "queue_wait_ms": state.queue_wait_ms(),
                "processing_ms": state.processing_ms(),
                "e2e_ms": state.e2e_ms(),
                "terminal_event": state.terminal_event,
                "job_status": state.job_status,
                "terminal_code": state.terminal_code,
                "submit_error": state.submit_error,
                "timed_out": state.timed_out,
                "late_terminal": state.late_terminal,
                "tool_started": state.tool_started,
                "tool_completed": state.tool_completed,
                "tool_failed": state.tool_failed,
            })


def stage_job_count(concurrency: int, jobs_per_level: int, jobs_factor: int) -> int:
    """At least jobs_per_level, and jobs_factor x concurrency so high levels reach steady state."""
    return max(jobs_per_level, jobs_factor * concurrency, concurrency)


def create_chats(
    client: BackendClient,
    count: int,
    run_id: str,
    concurrency: int,
    workers: int,
    created: list[int] | None = None,
) -> list[int]:
    created_lock = threading.Lock()

    def create_one(index: int) -> tuple[int, int]:
        title = f"E1-{run_id}-c{concurrency}-j{index:03d}"
        # Chat titles are capped at 50 code points by Backend; keep deterministic identifiers short.
        chat_id = client.create_chat(title[:48])
        if created is not None:
            with created_lock:
                created.append(chat_id)
        return index, chat_id

    results: list[tuple[int, int]] = []
    with ThreadPoolExecutor(max_workers=min(workers, count)) as executor:
        futures = [executor.submit(create_one, index) for index in range(1, count + 1)]
        for future in as_completed(futures):
            results.append(future.result())
    results.sort()
    return [chat_id for _index, chat_id in results]


def cleanup_chats(client: BackendClient, chat_ids: list[int], workers: int) -> list[int]:
    failures: list[int] = []
    lock = threading.Lock()

    def delete_one(chat_id: int):
        try:
            client.delete_chat(chat_id)
        except Exception:
            with lock:
                failures.append(chat_id)

    with ThreadPoolExecutor(max_workers=min(workers, max(1, len(chat_ids)))) as executor:
        list(executor.map(delete_one, chat_ids))
    return sorted(failures)


def run_stage(
    *,
    client: BackendClient,
    listener: SseListener,
    run_root: Path,
    run_id: str,
    concurrency: int,
    jobs: int,
    message: str,
    job_timeout: float,
    drain_timeout: float,
    fixture_workers: int,
    keep_chats: bool,
) -> StageResult:
    stage_dir = run_root / f"c{concurrency}"
    stage_dir.mkdir(parents=True, exist_ok=True)
    stage_started_utc = iso_utc()
    created_chat_ids: list[int] = []
    cleanup_failures: list[int] = []

    try:
        chat_ids = create_chats(client, jobs, run_id, concurrency, fixture_workers, created_chat_ids)
        states = [JobState(index, chat_id) for index, chat_id in enumerate(chat_ids, 1)]
        for state in states:
            listener.register(state)

        first_started_mono: float | None = None
        last_accepted_mono: float | None = None
        timing_lock = threading.Lock()

        def execute(state: JobState):
            nonlocal first_started_mono, last_accepted_mono
            state.started_at_utc = iso_utc()
            state.started_mono = time.perf_counter()
            with timing_lock:
                if first_started_mono is None or state.started_mono < first_started_mono:
                    first_started_mono = state.started_mono
            try:
                state.user_message_id = client.send_message(state.chat_id, message)
                state.accepted_at_utc = iso_utc()
                state.accepted_mono = time.perf_counter()
                with timing_lock:
                    if last_accepted_mono is None or state.accepted_mono > last_accepted_mono:
                        last_accepted_mono = state.accepted_mono
            except Exception as error:
                state.submit_error = f"{type(error).__name__}: {error}"
                state.done.set()
                return

            # job_timeout is measured from POST start, not from the 202 response.
            remaining = job_timeout - (time.perf_counter() - state.started_mono)
            if not state.done.wait(max(0.0, remaining)):
                # Keep listening: a late terminal event is still recorded as late_terminal.
                state.timed_out = True

        load_started_utc = iso_utc()
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [executor.submit(execute, state) for state in states]
            for future in as_completed(futures):
                future.result()
        load_ended_utc = iso_utc()

        # Drain: wait for timed-out but accepted jobs so their backlog does not leak
        # into the next concurrency level.
        drain_deadline = time.perf_counter() + drain_timeout
        pending = [s for s in states if s.accepted_mono is not None and not s.done.is_set()]
        for state in pending:
            state.done.wait(max(0.0, drain_deadline - time.perf_counter()))
        still_pending = [s for s in states if s.accepted_mono is not None and not s.done.is_set()]
        drain_ended_utc = iso_utc()

        completed = [state for state in states if state.terminal_event == SUCCESS_EVENT]
        on_time_completed = [state for state in completed if not state.late_terminal]
        failed_terminal = [
            state for state in states
            if state.terminal_event in TERMINAL_EVENTS and state.terminal_event != SUCCESS_EVENT
        ]
        submit_failed = [state for state in states if state.submit_error]
        timed_out = [state for state in states if state.timed_out]
        late_terminal = [state for state in states if state.late_terminal]
        accepted = [state for state in states if state.accepted_mono is not None]
        terminal = [state for state in states if state.terminal_mono is not None]
        acceptance_values = [value for state in states if (value := state.acceptance_ms()) is not None]
        e2e_values = [value for state in on_time_completed if (value := state.e2e_ms()) is not None]
        queue_values = [value for state in on_time_completed if (value := state.queue_wait_ms()) is not None]
        processing_values = [
            value for state in on_time_completed if (value := state.processing_ms()) is not None
        ]

        last_terminal_mono = max(
            (state.terminal_mono for state in terminal if state.terminal_mono is not None), default=None
        )
        elapsed_seconds = None
        throughput = None
        if first_started_mono is not None and last_terminal_mono is not None and last_terminal_mono > first_started_mono:
            elapsed_seconds = last_terminal_mono - first_started_mono
            throughput = len(completed) / elapsed_seconds

        drain_ms = None
        if last_accepted_mono is not None and last_terminal_mono is not None:
            drain_ms = max(0.0, (last_terminal_mono - last_accepted_mono) * 1000)

        status = "PASS"
        stop_reasons: list[str] = []
        if listener.broken.is_set():
            status = "FAIL"
            stop_reasons.append("SSE_DISCONNECTED")
        if submit_failed:
            status = "FAIL"
            stop_reasons.append("SUBMIT_FAILURE")
        if failed_terminal:
            status = "FAIL"
            stop_reasons.append("AI_TERMINAL_FAILURE")
        if timed_out:
            status = "FAIL"
            stop_reasons.append("JOB_TIMEOUT")
        if still_pending:
            status = "FAIL"
            stop_reasons.append("DRAIN_INCOMPLETE")
        if len(on_time_completed) != jobs:
            status = "FAIL"
            stop_reasons.append("INCOMPLETE_JOBS")

        metrics = {
            "schema_version": 2,
            "run_id": run_id,
            "stage": f"c{concurrency}",
            "workload": "stock-current-price-mock-e2e",
            "message": message,
            "concurrency": concurrency,
            "jobs": jobs,
            "stage_started_utc": stage_started_utc,
            "load_started_utc": load_started_utc,
            "load_ended_utc": load_ended_utc,
            "drain_ended_utc": drain_ended_utc,
            "accepted": len(accepted),
            "completed": len(completed),
            "completed_on_time": len(on_time_completed),
            "late_terminal": len(late_terminal),
            "pending_after_drain": len(still_pending),
            "terminal_failed": len(failed_terminal),
            "submit_failed": len(submit_failed),
            "timed_out": len(timed_out),
            "completion_rate": len(on_time_completed) / jobs if jobs else 0.0,
            "acceptance_latency": latency_summary(acceptance_values),
            "e2e_latency": latency_summary(e2e_values),
            "queue_wait_latency": latency_summary(queue_values),
            "processing_latency": latency_summary(processing_values),
            "observed_completion_throughput_jobs_per_s": throughput,
            "observed_batch_elapsed_seconds": elapsed_seconds,
            "post_accept_drain_ms": drain_ms,
            "run_status": status,
            "stop_reasons": stop_reasons,
            "note": (
                "Latency distributions use on-time completions only. queue_wait = POST start -> "
                "AI_JOB_STARTED observed via SSE (Backend, outbox relay, Kafka); processing = "
                "AI_JOB_STARTED -> terminal observed (worker, LLM, MCP). Both include the "
                "event return path. post_accept_drain_ms is not Kafka consumer lag recovery."
            ),
        }

        write_jobs_csv(stage_dir / "jobs.csv", states)
        (stage_dir / "metrics-summary.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return StageResult(concurrency=concurrency, metrics=metrics, directory=stage_dir)
    finally:
        # Runs on success, failure and Ctrl-C so synthetic chats never stay in the
        # shared SRE account (B1 fixture checks rely on a clean chat list).
        if not keep_chats and created_chat_ids:
            cleanup_failures = cleanup_chats(client, created_chat_ids, fixture_workers)
        (stage_dir / "metadata.json").write_text(
            json.dumps({
                "schema_version": 2,
                "chat_ids_created": len(created_chat_ids),
                "cleanup_attempted": not keep_chats,
                "cleanup_failure_count": len(cleanup_failures),
                "cleanup_failure_chat_ids": cleanup_failures,
            }, indent=2) + "\n",
            encoding="utf-8",
        )


def prepare_auth(env: dict[str, str], base_url: str, auth_state_file: str | None, minimum_ttl: float):
    state_path = normalized_auth_state_path(auth_state_file)
    try:
        auth = resolve_auth_credentials(
            state_path,
            env_access=env.get("ACCESS_TOKEN", "").strip(),
            env_refresh=env.get("REFRESH_TOKEN", "").strip(),
        )
        _subject, expiration = decode_jwt_identity(auth["access_token"])
        if expiration - time.time() > minimum_ttl:
            return auth["access_token"], auth["auth_source"], False
        refresh_token = auth.get("refresh_token", "")
        if not refresh_token:
            raise HarnessError("access token TTL is insufficient and no refresh token is available")
        new_access, new_refresh = refresh_auth_tokens(base_url, refresh_token)
        subject = validate_credentials(new_access, new_refresh, auth["subject"])
        persist_auth_state(new_access, new_refresh, subject, state_path)
        return new_access, "REFRESHED_STATE", True
    except AuthStateError as error:
        raise HarnessError(str(error)) from None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Saddallar E1 integrated AI flow load harness")
    parser.add_argument("--env-file", default="tests/sre/env/.env.e1")
    parser.add_argument("--auth-state-file")
    parser.add_argument("--levels", default=DEFAULT_LEVELS,
                        help="closed-loop concurrency stages, e.g. 3,6,12,24,48")
    parser.add_argument("--jobs-per-level", type=int, default=60,
                        help="minimum fresh one-message chats per stage")
    parser.add_argument("--jobs-factor", type=int, default=10,
                        help="stage jobs = max(--jobs-per-level, factor x concurrency); 0 disables")
    parser.add_argument("--job-timeout", type=float, default=30.0,
                        help="seconds from POST start to terminal SSE event")
    parser.add_argument("--http-timeout", type=float, default=10.0)
    parser.add_argument("--cooldown", type=float, default=5.0)
    parser.add_argument("--drain-timeout", type=float, default=60.0,
                        help="seconds to wait after load for accepted-but-unfinished jobs")
    parser.add_argument("--max-campaign-minutes", type=float, default=25.0,
                        help="do not start a new stage after this; SSE emitter and access token last 30 min")
    parser.add_argument("--fixture-workers", type=int, default=12)
    parser.add_argument("--message", default=DEFAULT_MESSAGE)
    parser.add_argument("--run-id")
    parser.add_argument("--results-root", default="tests/sre/results")
    parser.add_argument("--keep-chats", action="store_true")
    parser.add_argument("--continue-on-fail", action="store_true")
    parser.add_argument("--token-min-ttl", type=float, default=1800.0)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        levels = parse_levels(args.levels)
        if args.jobs_per_level <= 0:
            raise HarnessError("--jobs-per-level must be positive")
        if args.jobs_factor < 0:
            raise HarnessError("--jobs-factor cannot be negative")
        if args.job_timeout <= 0 or args.http_timeout <= 0 or args.fixture_workers <= 0:
            raise HarnessError("timeouts and worker counts must be positive")
        if args.cooldown < 0 or args.drain_timeout < 0 or args.max_campaign_minutes <= 0:
            raise HarnessError("--cooldown/--drain-timeout must be >= 0 and --max-campaign-minutes > 0")
        stage_jobs = {
            level: stage_job_count(level, args.jobs_per_level, args.jobs_factor) for level in levels
        }

        env_path = Path(args.env_file)
        env = parse_env_file(env_path)
        raw_base_url = env.get("BASE_URL", "").strip()
        if not raw_base_url:
            raise HarnessError("BASE_URL is required in the E1 env file")
        base_url = validate_base_url(
            raw_base_url,
            allow_prod=env.get("SRE_ALLOW_PROD", ""),
            expected_host=env.get("EXPECTED_HOST", ""),
        )
        expected_email = env.get("SRE_TEST_USER_EMAIL", "").strip()
        if not expected_email:
            raise HarnessError("SRE_TEST_USER_EMAIL is required")
        sse_event_name = env.get("E1_SSE_EVENT_NAME", DEFAULT_SSE_EVENT).strip() or DEFAULT_SSE_EVENT

        access_token, auth_source, auth_state_updated = prepare_auth(
            env, base_url, args.auth_state_file, args.token_min_ttl
        )
        client = BackendClient(base_url, access_token, args.http_timeout)
        client.verify_user(expected_email)

        run_id = args.run_id or utc_now().strftime("E1-%Y%m%d-%H%M%S")
        if any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for char in run_id):
            raise HarnessError("run id may contain only letters, numbers, dot, underscore, and hyphen")
        run_root = Path(args.results_root) / run_id
        run_root.mkdir(parents=True, exist_ok=False)

        listener = SseListener(
            base_url,
            access_token,
            sse_event_name,
            run_root / "sse-events.jsonl",
        )
        listener.start()
        campaign_started = time.perf_counter()
        results: list[StageResult] = []
        campaign_stop_reason: str | None = None
        try:
            for index, concurrency in enumerate(levels):
                if listener.broken.is_set():
                    campaign_stop_reason = "SSE_DISCONNECTED"
                    print(f"[E1] SSE listener is down ({listener.error}); stopping campaign", flush=True)
                    break
                if time.perf_counter() - campaign_started > args.max_campaign_minutes * 60:
                    campaign_stop_reason = "CAMPAIGN_TIME_BUDGET"
                    print("[E1] campaign time budget reached; stopping before the next level", flush=True)
                    break
                print(f"[E1] concurrency={concurrency}, jobs={stage_jobs[concurrency]} ...", flush=True)
                stage = run_stage(
                    client=client,
                    listener=listener,
                    run_root=run_root,
                    run_id=run_id,
                    concurrency=concurrency,
                    jobs=stage_jobs[concurrency],
                    message=args.message,
                    job_timeout=args.job_timeout,
                    drain_timeout=args.drain_timeout,
                    fixture_workers=args.fixture_workers,
                    keep_chats=args.keep_chats,
                )
                results.append(stage)
                metrics = stage.metrics
                e2e = metrics["e2e_latency"]
                print(
                    f"[E1] c={concurrency} status={metrics['run_status']} "
                    f"completed={metrics['completed']}/{metrics['jobs']} "
                    f"throughput={metrics['observed_completion_throughput_jobs_per_s']} "
                    f"p95={e2e['p95_ms']}ms p99={e2e['p99_ms']}ms "
                    f"queue_p95={metrics['queue_wait_latency']['p95_ms']}ms "
                    f"processing_p95={metrics['processing_latency']['p95_ms']}ms",
                    flush=True,
                )
                if metrics["run_status"] != "PASS" and not args.continue_on_fail:
                    campaign_stop_reason = "STAGE_FAILED"
                    print("[E1] stage failed; stopping campaign before the next level", flush=True)
                    break
                if index + 1 < len(levels) and args.cooldown:
                    time.sleep(args.cooldown)
        finally:
            listener.stop()

        all_levels_ran = len(results) == len(levels)
        campaign_status = (
            "PASS"
            if results and all_levels_ran and all(r.metrics["run_status"] == "PASS" for r in results)
            else "FAIL"
        )
        summary = {
            "schema_version": 1,
            "run_id": run_id,
            "workload": "stock-current-price-mock-e2e",
            "base_url_host": __import__("urllib.parse").parse.urlsplit(base_url).hostname,
            "auth_source": auth_source,
            "auth_state_updated": auth_state_updated,
            "levels_requested": levels,
            "jobs_per_level": args.jobs_per_level,
            "jobs_factor": args.jobs_factor,
            "stage_jobs": {f"c{level}": count for level, count in stage_jobs.items()},
            "job_timeout_seconds": args.job_timeout,
            "drain_timeout_seconds": args.drain_timeout,
            "sse_event_name": sse_event_name,
            "campaign_status": campaign_status,
            "campaign_stop_reason": campaign_stop_reason,
            "sse_listener_error": listener.error,
            "sse_event_counts": listener.event_counts,
            "stages": [result.metrics for result in results],
            "created_at_utc": iso_utc(),
        }
        (run_root / "campaign-summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"[E1] results: {run_root}")
        return 0 if campaign_status == "PASS" else 2

    except (HarnessError, SreInputError) as error:
        print(f"E1_HARNESS_ERROR: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("E1_HARNESS_INTERRUPTED", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
