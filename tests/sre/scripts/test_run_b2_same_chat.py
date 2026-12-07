"""Offline tests for the B2 same-chat concurrency harness (no network, no Backend)."""

import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
_spec = importlib.util.spec_from_file_location("run_b2_same_chat", SCRIPT_DIR / "run-b2-same-chat.py")
b2 = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = b2
_spec.loader.exec_module(b2)


class FakeBackend:
    """Same-chat guard simulator. `accept_limit` > 1 simulates a broken guard."""

    def __init__(self, recorder, *, accept_limit=1, release=True, burst_status=None, late_marker=None):
        self.recorder = recorder
        self.accept_limit = accept_limit
        self.release = release
        self.burst_status = burst_status  # e.g. 500 for one request of the burst
        self.lock = threading.Lock()
        self.active = {}
        self.messages = {}
        self.next_job = 100
        self.deleted = []
        self.sink = io.StringIO()
        self.injected = False
        self.late_marker = late_marker  # request whose content contains this arrives 0.3 s late

    @staticmethod
    def _result(status, content, *, code=None, message_id=None, sent=None):
        now = time.perf_counter()
        return {"status": status, "error_code": code, "message_id": message_id,
                "sent_mono": sent if sent is not None else now, "received_mono": now,
                "elapsed_ms": (now - (sent if sent is not None else now)) * 1000,
                "transport_error": None, "content": content}

    def create_chat(self, _title):
        return 7

    def delete_chat(self, chat_id):
        self.deleted.append(chat_id)

    def _emit(self, event_type, chat_id, job_id):
        data = json.dumps({"eventType": event_type, "chatId": chat_id, "aiJobId": job_id})
        self.recorder._dispatch("ai-chat-event", None, data, self.sink)

    def _finish(self, chat_id, job_id):
        with self.lock:
            self.messages[chat_id].append({"role": "ASSISTANT", "content": "answer"})
            self.active[chat_id] -= 1
        self._emit("AI_JOB_STARTED", chat_id, job_id)
        self._emit("AI_JOB_COMPLETED", chat_id, job_id)

    def post_message_raw(self, chat_id, content):
        sent = time.perf_counter()
        if self.late_marker and self.late_marker in content:
            time.sleep(0.3)  # arrives after the first job (0.05 s) has finished
        with self.lock:
            if self.burst_status and not self.injected:
                self.injected = True
                return self._result(self.burst_status, content, sent=sent)
            active = self.active.get(chat_id, 0)
            limit = self.accept_limit if "follow-up" not in content else 1
            if active >= limit or ("follow-up" in content and not self.release):
                return self._result(409, content, code=b2.GUARD_CODE, sent=sent)
            self.active[chat_id] = active + 1
            self.messages.setdefault(chat_id, []).append({"role": "USER", "content": content})
            self.next_job += 1
            job_id = self.next_job
        threading.Timer(0.05, self._finish, args=(chat_id, job_id)).start()
        return self._result(202, content, message_id=job_id, sent=sent)

    def list_messages(self, chat_id):
        with self.lock:
            return list(self.messages.get(chat_id, []))


class B2HarnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.recorder = b2.ChatEventRecorder("https://example.invalid", "t", "ai-chat-event",
                                             Path(self.tmp.name) / "sse.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def round(self, backend, n=5):
        return b2.run_round(client=backend, recorder=self.recorder, run_id="t", concurrency=n,
                            round_index=1, message="m", terminal_timeout=2.0, keep_chats=False)

    def test_correct_guard_passes_and_cleans_up(self):
        backend = FakeBackend(self.recorder)
        result = self.round(backend)
        self.assertEqual("PASS", result["verdict"], result)
        self.assertEqual((1, 4), (result["accepted"], result["guard_409"]))
        self.assertEqual((2, 2, 2), (result["distinct_ai_jobs"], result["completed_events"],
                                     result["assistant_messages"]))
        self.assertEqual(202, result["followup_status"])
        self.assertEqual([7], backend.deleted)

    def test_two_accepted_is_a_guard_violation(self):
        result = self.round(FakeBackend(self.recorder, accept_limit=2))
        self.assertEqual("GUARD_VIOLATION", result["verdict"])
        self.assertIn("GUARD_VIOLATION", b2.CORRECTNESS_VERDICTS)

    def test_guard_not_released_after_completion(self):
        result = self.round(FakeBackend(self.recorder, release=False))
        self.assertEqual("RELEASE_FAIL", result["verdict"])
        self.assertEqual(409, result["followup_status"])

    def test_server_error_in_burst_is_unexpected_status(self):
        result = self.round(FakeBackend(self.recorder, burst_status=500))
        self.assertEqual("UNEXPECTED_STATUS", result["verdict"])
        self.assertIn("500", result["unexpected_statuses"])

    def test_late_accept_after_release_is_sequential_reaccept_not_violation(self):
        result = self.round(FakeBackend(self.recorder, late_marker="q02"))
        self.assertEqual(b2.REACCEPT_VERDICT, result["verdict"], result)
        self.assertNotIn(result["verdict"], b2.CORRECTNESS_VERDICTS)
        self.assertEqual(2, result["accepted"])
        self.assertFalse(result["condition_met"])

    def test_long_job_round_meets_test_condition(self):
        backend = FakeBackend(self.recorder)
        result = self.round(backend)
        # Fake burst responses are immediate; the first job ends ~50 ms later.
        self.assertTrue(result["condition_met"], result)

    def test_summary_counts_correctness_violations(self):
        rounds = [
            {"concurrency": 2, "verdict": "PASS", "burst_latency_ms": [1.0, 2.0]},
            {"concurrency": 2, "verdict": "GUARD_VIOLATION", "burst_latency_ms": [3.0, 4.0]},
            {"concurrency": 2, "verdict": b2.REACCEPT_VERDICT, "burst_latency_ms": [1.0, 9.0],
             "condition_met": False},
        ]
        [level] = b2.summarize(rounds, [2])
        self.assertEqual(1, level["pass"])
        self.assertEqual(1, level["correctness_violations"])
        self.assertEqual(1, level["sequential_reaccepts"])
        self.assertEqual(1, level["rounds_condition_not_met"])
        self.assertEqual(9.0, level["burst_request_latency"]["max_ms"])


if __name__ == "__main__":
    unittest.main()
