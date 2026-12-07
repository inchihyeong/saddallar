"""Offline tests for the E1 integrated harness (no network, no Backend)."""

import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
_spec = importlib.util.spec_from_file_location("run_e1_integrated", SCRIPT_DIR / "run-e1-integrated.py")
e1 = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = e1  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(e1)


def event(event_type, chat_id, **extra):
    payload = {"eventType": event_type, "chatId": chat_id, "aiJobId": chat_id * 10}
    payload.update(extra)
    return json.dumps(payload)


class FakeClient:
    """Backend stand-in: every message is accepted and completes via the listener."""

    def __init__(self, listener, *, never_start=(), late=(), fail_create_at=None):
        self.listener = listener
        self.never_start = set(never_start)
        self.late = dict(late)  # ordinal/chat_id -> delay seconds for a late terminal
        self.fail_create_at = fail_create_at
        self.created = 0
        self.deleted = []
        self.lock = threading.Lock()
        self.sink = io.StringIO()

    def create_chat(self, _title):
        with self.lock:
            self.created += 1
            if self.fail_create_at is not None and self.created == self.fail_create_at:
                raise e1.HarnessError("create failed")
            return 1000 + self.created

    def _emit(self, event_type, chat_id):
        self.listener._dispatch("ai-chat-event", None, event(event_type, chat_id), self.sink)

    def send_message(self, chat_id, _content):
        if chat_id not in self.never_start:
            delay = self.late.get(chat_id, 0.0)

            def complete():
                self._emit("AI_JOB_STARTED", chat_id)
                self._emit("AI_JOB_COMPLETED", chat_id)

            threading.Timer(0.01 + delay, complete).start()
        return chat_id + 5000

    def delete_chat(self, chat_id):
        with self.lock:
            self.deleted.append(chat_id)


def run_stage(tmp, client, listener, *, jobs, concurrency=2, job_timeout=0.3, drain_timeout=1.0):
    return e1.run_stage(
        client=client, listener=listener, run_root=Path(tmp), run_id="t",
        concurrency=concurrency, jobs=jobs, message="m",
        job_timeout=job_timeout, drain_timeout=drain_timeout,
        fixture_workers=2, keep_chats=False,
    )


class E1HarnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.listener = e1.SseListener("https://example.invalid", "t", "ai-chat-event",
                                       Path(self.tmp.name) / "sse.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def test_stage_job_count_scales_with_concurrency(self):
        self.assertEqual(60, e1.stage_job_count(3, 60, 10))
        self.assertEqual(480, e1.stage_job_count(48, 60, 10))
        self.assertEqual(60, e1.stage_job_count(48, 60, 0))
        self.assertEqual(8, e1.stage_job_count(8, 1, 0))  # never fewer jobs than concurrency

    def test_started_then_completed_splits_queue_and_processing(self):
        state = e1.JobState(1, 7)
        state.started_mono = 0.0
        self.listener.register(state)
        sink = io.StringIO()
        self.listener._dispatch("ai-chat-event", None, event("AI_JOB_STARTED", 7), sink)
        self.listener._dispatch("ai-chat-event", None, event("AI_JOB_COMPLETED", 7, jobStatus="COMPLETED"), sink)
        self.assertEqual("AI_JOB_COMPLETED", state.terminal_event)
        self.assertIsNotNone(state.queue_wait_ms())
        self.assertIsNotNone(state.processing_ms())
        self.assertFalse(state.late_terminal)
        self.assertTrue(state.done.is_set())

    def test_terminal_after_timeout_is_recorded_as_late(self):
        state = e1.JobState(1, 7)
        state.timed_out = True
        self.listener.register(state)
        self.listener._dispatch("ai-chat-event", None, event("AI_JOB_COMPLETED", 7), io.StringIO())
        self.assertTrue(state.late_terminal)
        self.assertEqual("AI_JOB_COMPLETED", state.terminal_event)

    def test_server_side_stream_end_mid_campaign_marks_listener_broken(self):
        release = threading.Event()

        class Response:
            headers = {"Content-Type": "text/event-stream"}

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def getcode(self):
                return 200

            def __iter__(self):
                yield b": heartbeat\n"
                release.wait(2)  # stream stays open until the "server" ends it

            def close(self):
                pass

        opener = mock.Mock()
        opener.open.return_value = Response()
        with mock.patch.object(e1, "build_opener", return_value=opener):
            self.listener.start(timeout=2)
            self.assertFalse(self.listener.broken.is_set())
            release.set()
            self.listener.thread.join(timeout=2)
        self.assertTrue(self.listener.broken.is_set())
        self.assertIn("ended by server", self.listener.error)

    def test_all_jobs_complete_and_split_latencies_are_reported(self):
        client = FakeClient(self.listener)
        result = run_stage(self.tmp.name, client, self.listener, jobs=6)
        metrics = result.metrics
        self.assertEqual("PASS", metrics["run_status"], metrics["stop_reasons"])
        self.assertEqual(6, metrics["completed_on_time"])
        self.assertIsNotNone(metrics["queue_wait_latency"]["p95_ms"])
        self.assertIsNotNone(metrics["processing_latency"]["p95_ms"])
        self.assertEqual(sorted(range(1001, 1007)), sorted(client.deleted))

    def test_late_completion_is_drained_and_not_counted_on_time(self):
        client = FakeClient(self.listener, late={1002: 0.5})
        metrics = run_stage(self.tmp.name, client, self.listener, jobs=4,
                            job_timeout=0.2, drain_timeout=2.0).metrics
        self.assertEqual("FAIL", metrics["run_status"])
        self.assertIn("JOB_TIMEOUT", metrics["stop_reasons"])
        self.assertNotIn("DRAIN_INCOMPLETE", metrics["stop_reasons"])
        self.assertEqual(1, metrics["late_terminal"])
        self.assertEqual(0, metrics["pending_after_drain"])
        self.assertEqual(3, metrics["completed_on_time"])

    def test_job_that_never_finishes_is_reported_as_drain_incomplete(self):
        client = FakeClient(self.listener, never_start={1001})
        metrics = run_stage(self.tmp.name, client, self.listener, jobs=3,
                            job_timeout=0.2, drain_timeout=0.2).metrics
        self.assertIn("DRAIN_INCOMPLETE", metrics["stop_reasons"])
        self.assertEqual(1, metrics["pending_after_drain"])

    def test_chats_are_cleaned_up_even_when_stage_setup_fails(self):
        client = FakeClient(self.listener, fail_create_at=3)
        with self.assertRaises(e1.HarnessError):
            run_stage(self.tmp.name, client, self.listener, jobs=5)
        self.assertTrue(client.deleted)
        self.assertNotIn(1003, client.deleted)
        metadata = json.loads((Path(self.tmp.name) / "c2" / "metadata.json").read_text())
        self.assertEqual(len(client.deleted), metadata["chat_ids_created"])


if __name__ == "__main__":
    unittest.main()
