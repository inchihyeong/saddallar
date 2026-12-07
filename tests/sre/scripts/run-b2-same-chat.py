#!/usr/bin/env python3
"""B2: same-chat concurrent message correctness across multiple Backend Pods.

Each round creates a fresh chat and fires N POST /messages at the same instant
(threading.Barrier). The Backend must serialize them (Chat row FOR UPDATE +
active-job partial unique index): exactly one 202, N-1 x 409
CHAT_AI_JOB_IN_PROGRESS, one AI job, one assistant answer. After that job
finishes, one more message must be accepted again (guard released).

Reuses the E1 harness for auth, the SSE listener and the Backend client.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
_spec = importlib.util.spec_from_file_location("run_e1_integrated", SCRIPT_DIR / "run-e1-integrated.py")
e1 = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = e1
_spec.loader.exec_module(e1)

HarnessError = e1.HarnessError
GUARD_CODE = "CHAT_AI_JOB_IN_PROGRESS"
DEFAULT_LEVELS = "2,5,10,20"
DEFAULT_MESSAGE = "삼성전자 현재가 알려줘"
CORRECTNESS_VERDICTS = {"GUARD_VIOLATION", "MESSAGE_MISMATCH"}
# Second 202 arrived only after the first job's terminal event was observed: the
# guard had legitimately been released. Not a correctness failure, but the round
# did not test concurrency (jobs finish faster than the burst's arrival spread).
REACCEPT_VERDICT = "SEQUENTIAL_REACCEPT"


class B2Client:
    """Thin additions to the E1 BackendClient that keep raw HTTP outcomes."""

    def __init__(self, base: Any):
        self.base = base

    def create_chat(self, title: str) -> int:
        return self.base.create_chat(title)

    def delete_chat(self, chat_id: int):
        self.base.delete_chat(chat_id)

    def post_message_raw(self, chat_id: int, content: str) -> dict[str, Any]:
        """Return status/error code instead of raising, so 409s are data."""
        path = f"/api/v1/chats/{chat_id}/messages"
        body = json.dumps({"content": content}, ensure_ascii=False).encode("utf-8")
        request = Request(
            self.base.base_url + path,
            data=body,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.base.access_token}",
            },
            method="POST",
        )
        started = time.perf_counter()
        status, raw = 0, b""
        transport_error = None
        try:
            with self.base.opener.open(request, timeout=self.base.timeout) as response:
                status, raw = response.getcode(), response.read()
        except HTTPError as error:
            status = error.code
            try:
                raw = error.read()
            except Exception:
                raw = b""
            error.close()
        except (URLError, TimeoutError, OSError) as error:
            transport_error = type(error).__name__
        elapsed_ms = (time.perf_counter() - started) * 1000
        error_code = None
        message_id = None
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = None
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, dict) and isinstance(data.get("messageId"), int):
                message_id = data["messageId"]
            error = payload.get("error")
            if isinstance(error, dict) and isinstance(error.get("code"), str):
                error_code = error["code"]
        return {
            "status": status,
            "error_code": error_code,
            "message_id": message_id,
            "sent_mono": started,
            "received_mono": started + elapsed_ms / 1000,
            "elapsed_ms": elapsed_ms,
            "transport_error": transport_error,
            "content": content,
        }

    def list_messages(self, chat_id: int) -> list[dict[str, Any]]:
        path = f"/api/v1/chats/{chat_id}/messages?size=50"
        data = self.base.unwrap(self.base.request("GET", path, 200), path)
        messages = data.get("messages")
        if not isinstance(messages, list):
            raise HarnessError("message list returned an unexpected shape")
        return messages


class ChatEventRecorder(e1.SseListener):
    """E1 SSE listener that additionally keeps every AI event per chat."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.chat_events: dict[int, list[dict[str, Any]]] = {}
        self.chat_condition = threading.Condition()

    def _dispatch(self, event_name, event_id, data, event_file):
        super()._dispatch(event_name, event_id, data, event_file)
        if event_name != self.expected_event:
            return
        try:
            payload = json.loads(data) if data else None
        except json.JSONDecodeError:
            return
        if not isinstance(payload, dict):
            return
        chat_id = payload.get("chatId")
        if isinstance(chat_id, bool) or not isinstance(chat_id, int):
            return
        with self.chat_condition:
            self.chat_events.setdefault(chat_id, []).append({
                "eventType": payload.get("eventType"),
                "aiJobId": payload.get("aiJobId"),
                "mono": time.perf_counter(),
            })
            self.chat_condition.notify_all()

    def events_for(self, chat_id: int) -> list[dict[str, Any]]:
        with self.chat_condition:
            return list(self.chat_events.get(chat_id, []))

    def wait_terminals(self, chat_id: int, count: int, timeout: float) -> bool:
        deadline = time.perf_counter() + timeout

        def reached():
            events = self.chat_events.get(chat_id, [])
            return sum(1 for e in events if e["eventType"] in e1.TERMINAL_EVENTS) >= count

        with self.chat_condition:
            while not reached():
                remaining = deadline - time.perf_counter()
                if remaining <= 0 or self.broken.is_set():
                    return False
                self.chat_condition.wait(min(remaining, 0.5))
            return True


def fire_concurrently(client: B2Client, chat_id: int, contents: list[str]) -> list[dict[str, Any]]:
    barrier = threading.Barrier(len(contents))

    def send(content: str) -> dict[str, Any]:
        barrier.wait()
        return client.post_message_raw(chat_id, content)

    with ThreadPoolExecutor(max_workers=len(contents)) as executor:
        return list(executor.map(send, contents))


def run_round(
    *,
    client: B2Client,
    recorder: ChatEventRecorder,
    run_id: str,
    concurrency: int,
    round_index: int,
    message: str,
    terminal_timeout: float,
    keep_chats: bool,
) -> dict[str, Any]:
    chat_id = client.create_chat(f"B2-{run_id}-n{concurrency}-r{round_index:02d}"[:48])
    try:
        contents = [f"{message} [B2 r{round_index} q{i:02d}]" for i in range(1, concurrency + 1)]
        burst = fire_concurrently(client, chat_id, contents)
        accepted = [r for r in burst if r["status"] == 202]
        guarded = [r for r in burst if r["status"] == 409 and r["error_code"] == GUARD_CODE]
        unexpected = [r for r in burst if r not in accepted and r not in guarded]

        first_done = recorder.wait_terminals(chat_id, len(accepted), terminal_timeout) if accepted else True

        followup = None
        followup_done = False
        if first_done and len(accepted) == 1:
            followup = client.post_message_raw(chat_id, f"{message} [B2 r{round_index} follow-up]")
            if followup["status"] == 202:
                followup_done = recorder.wait_terminals(chat_id, 2, terminal_timeout)

        events = recorder.events_for(chat_id)
        job_ids = {e["aiJobId"] for e in events if isinstance(e["aiJobId"], int)}
        burst_start = min(r["sent_mono"] for r in burst)
        burst_spread_ms = (max(r["received_mono"] for r in burst) - burst_start) * 1000
        terminal_times = sorted(e["mono"] for e in events if e["eventType"] in e1.TERMINAL_EVENTS)
        first_terminal_ms = (terminal_times[0] - burst_start) * 1000 if terminal_times else None
        last_accept_mono = max((r["received_mono"] for r in accepted), default=None)
        # Conservative: a 202 received after the first terminal event was observed
        # may have been committed after the guard was released.
        reaccept_after_release = (
            len(accepted) == 2 and terminal_times and last_accept_mono > terminal_times[0]
        )
        terminals = [e["eventType"] for e in events if e["eventType"] in e1.TERMINAL_EVENTS]
        completed = terminals.count(e1.SUCCESS_EVENT)

        messages = client.list_messages(chat_id)
        user_contents = sorted(m.get("content") for m in messages if m.get("role") == "USER")
        assistant_count = sum(1 for m in messages if m.get("role") == "ASSISTANT")
        expected_user = sorted(
            [r["content"] for r in accepted]
            + ([followup["content"]] if followup and followup["status"] == 202 else [])
        )

        if len(accepted) > 1 and not reaccept_after_release:
            verdict = "GUARD_VIOLATION"
        elif user_contents != expected_user or assistant_count != completed:
            verdict = "MESSAGE_MISMATCH"
        elif unexpected:
            verdict = "UNEXPECTED_STATUS"
        elif not accepted:
            verdict = "NO_ACCEPT"
        elif not first_done:
            verdict = "TERMINAL_MISSING"
        elif any(t != e1.SUCCESS_EVENT for t in terminals):
            verdict = "AI_FAILED"
        elif reaccept_after_release:
            verdict = REACCEPT_VERDICT if len(job_ids) == 2 and completed == 2 else "GUARD_VIOLATION"
        elif followup is None or followup["status"] != 202 or not followup_done:
            verdict = "RELEASE_FAIL"
        elif len(job_ids) != 2 or completed != 2:
            verdict = "GUARD_VIOLATION"
        else:
            verdict = "PASS"

        return {
            "concurrency": concurrency,
            "round": round_index,
            "chat_id": chat_id,
            "verdict": verdict,
            "accepted": len(accepted),
            "guard_409": len(guarded),
            "unexpected": len(unexpected),
            "unexpected_statuses": ";".join(
                f"{r['status']}:{r['error_code'] or r['transport_error'] or ''}" for r in unexpected
            ),
            "burst_latency_ms": [round(r["elapsed_ms"], 1) for r in burst],
            "burst_spread_ms": round(burst_spread_ms, 1),
            "first_terminal_after_burst_ms": round(first_terminal_ms, 1) if first_terminal_ms is not None else None,
            # The round tests concurrency only if the first job outlives every burst request.
            "condition_met": first_terminal_ms is not None and first_terminal_ms > burst_spread_ms,
            "followup_status": followup["status"] if followup else None,
            "distinct_ai_jobs": len(job_ids),
            "completed_events": completed,
            "terminal_events": len(terminals),
            "user_messages": len(user_contents),
            "assistant_messages": assistant_count,
        }
    finally:
        if not keep_chats:
            try:
                client.delete_chat(chat_id)
            except Exception:
                pass


ROUND_FIELDS = [
    "concurrency", "round", "chat_id", "verdict", "accepted", "guard_409", "unexpected",
    "unexpected_statuses", "followup_status", "distinct_ai_jobs", "completed_events",
    "terminal_events", "user_messages", "assistant_messages", "burst_latency_ms",
    "burst_spread_ms", "first_terminal_after_burst_ms", "condition_met",
]


def summarize(rounds: list[dict[str, Any]], levels: list[int]) -> list[dict[str, Any]]:
    summary = []
    for level in levels:
        level_rounds = [r for r in rounds if r["concurrency"] == level]
        if not level_rounds:
            continue
        verdicts: dict[str, int] = {}
        for r in level_rounds:
            verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
        latencies = [value for r in level_rounds for value in r["burst_latency_ms"]]
        summary.append({
            "concurrency": level,
            "rounds": len(level_rounds),
            "pass": verdicts.get("PASS", 0),
            "verdicts": verdicts,
            "correctness_violations": sum(verdicts.get(v, 0) for v in CORRECTNESS_VERDICTS),
            "sequential_reaccepts": verdicts.get(REACCEPT_VERDICT, 0),
            "rounds_condition_not_met": sum(1 for r in level_rounds if not r.get("condition_met", True)),
            "burst_request_latency": e1.latency_summary(latencies),
        })
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Saddallar B2 same-chat concurrency correctness")
    parser.add_argument("--env-file", default="tests/sre/env/.env.e1")
    parser.add_argument("--auth-state-file")
    parser.add_argument("--levels", default=DEFAULT_LEVELS, help="requests fired at one chat per round")
    parser.add_argument("--rounds", type=int, default=10, help="fresh chats per level")
    parser.add_argument("--terminal-timeout", type=float, default=30.0)
    parser.add_argument("--http-timeout", type=float, default=10.0)
    parser.add_argument("--message", default=DEFAULT_MESSAGE)
    parser.add_argument("--run-id")
    parser.add_argument("--results-root", default="tests/sre/results")
    parser.add_argument("--keep-chats", action="store_true")
    parser.add_argument("--max-campaign-minutes", type=float, default=25.0)
    parser.add_argument("--token-min-ttl", type=float, default=1800.0)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        levels = e1.parse_levels(args.levels)
        if min(levels) < 2:
            raise HarnessError("--levels must be >= 2 (same-chat concurrency needs at least two requests)")
        if args.rounds <= 0 or args.terminal_timeout <= 0 or args.http_timeout <= 0:
            raise HarnessError("--rounds and timeouts must be positive")

        env = e1.parse_env_file(Path(args.env_file))
        raw_base_url = env.get("BASE_URL", "").strip()
        if not raw_base_url:
            raise HarnessError("BASE_URL is required in the env file")
        base_url = e1.validate_base_url(
            raw_base_url,
            allow_prod=env.get("SRE_ALLOW_PROD", ""),
            expected_host=env.get("EXPECTED_HOST", ""),
        )
        expected_email = env.get("SRE_TEST_USER_EMAIL", "").strip()
        if not expected_email:
            raise HarnessError("SRE_TEST_USER_EMAIL is required")
        sse_event_name = env.get("E1_SSE_EVENT_NAME", e1.DEFAULT_SSE_EVENT).strip() or e1.DEFAULT_SSE_EVENT

        access_token, auth_source, auth_state_updated = e1.prepare_auth(
            env, base_url, args.auth_state_file, args.token_min_ttl
        )
        base_client = e1.BackendClient(base_url, access_token, args.http_timeout)
        base_client.verify_user(expected_email)
        client = B2Client(base_client)

        run_id = args.run_id or e1.utc_now().strftime("B2-%Y%m%d-%H%M%S")
        if any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for c in run_id):
            raise HarnessError("run id may contain only letters, numbers, dot, underscore, and hyphen")
        run_root = Path(args.results_root) / run_id
        run_root.mkdir(parents=True, exist_ok=False)

        recorder = ChatEventRecorder(base_url, access_token, sse_event_name, run_root / "sse-events.jsonl")
        recorder.start()
        started = time.perf_counter()
        rounds: list[dict[str, Any]] = []
        stop_reason = None
        try:
            for level in levels:
                for index in range(1, args.rounds + 1):
                    if recorder.broken.is_set():
                        stop_reason = "SSE_DISCONNECTED"
                        break
                    if time.perf_counter() - started > args.max_campaign_minutes * 60:
                        stop_reason = "CAMPAIGN_TIME_BUDGET"
                        break
                    result = run_round(
                        client=client, recorder=recorder, run_id=run_id,
                        concurrency=level, round_index=index, message=args.message,
                        terminal_timeout=args.terminal_timeout, keep_chats=args.keep_chats,
                    )
                    rounds.append(result)
                    print(
                        f"[B2] n={level} r={index} {result['verdict']} "
                        f"202={result['accepted']} 409={result['guard_409']} other={result['unexpected']} "
                        f"jobs={result['distinct_ai_jobs']} follow-up={result['followup_status']}",
                        flush=True,
                    )
                if stop_reason:
                    print(f"[B2] stopping: {stop_reason}", flush=True)
                    break
        finally:
            recorder.stop()

        with (run_root / "rounds.csv").open("w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=ROUND_FIELDS)
            writer.writeheader()
            for r in rounds:
                writer.writerow({**r, "burst_latency_ms": json.dumps(r["burst_latency_ms"])})

        levels_summary = summarize(rounds, levels)
        all_ran = len(rounds) == len(levels) * args.rounds
        correctness_violations = sum(s["correctness_violations"] for s in levels_summary)
        condition_not_met = sum(s["rounds_condition_not_met"] for s in levels_summary)
        if correctness_violations:
            status = "CORRECTNESS_FAIL"
        elif not all_ran or any(r["verdict"] not in ("PASS", REACCEPT_VERDICT) for r in rounds):
            status = "FAIL"
        elif condition_not_met or any(r["verdict"] == REACCEPT_VERDICT for r in rounds):
            # Correct so far, but some rounds did not actually overlap the burst with
            # an active job; raise LLM_MOCK_DELAY_MS and rerun to claim PASS.
            status = "INCONCLUSIVE"
        else:
            status = "PASS"
        summary = {
            "schema_version": 1,
            "run_id": run_id,
            "workload": "same-chat-concurrent-messages",
            "base_url_host": __import__("urllib.parse").parse.urlsplit(base_url).hostname,
            "auth_source": auth_source,
            "auth_state_updated": auth_state_updated,
            "levels_requested": levels,
            "rounds_per_level": args.rounds,
            "status": status,
            "stop_reason": stop_reason,
            "correctness_violations": correctness_violations,
            "rounds_condition_not_met": condition_not_met,
            "sse_listener_error": recorder.error,
            "levels": levels_summary,
            "created_at_utc": e1.iso_utc(),
        }
        (run_root / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"[B2] status={status} correctness_violations={correctness_violations} "
              f"rounds_condition_not_met={condition_not_met} results: {run_root}")
        if condition_not_met:
            print("[B2] some jobs finished before the burst fully arrived; raise LLM_MOCK_DELAY_MS "
                  "(e.g. 1500) so every burst request overlaps an active job", flush=True)
        return 0 if status == "PASS" else 2
    except (HarnessError, e1.SreInputError) as error:
        print(f"B2_HARNESS_ERROR: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("B2_HARNESS_INTERRUPTED", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
