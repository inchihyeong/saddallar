"""Offline tests for analyze-worker-failover.py with synthetic jobs."""

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("analyze_worker_failover", SCRIPT_DIR / "analyze-worker-failover.py")
awf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(awf)

T0 = datetime(2026, 9, 27, 10, 0, tzinfo=timezone.utc)


def job(start_s, e2e_ms, event="AI_JOB_COMPLETED", late=False, timed_out=False):
    started = T0 + timedelta(seconds=start_s)
    return {"started": started, "terminal": started + timedelta(milliseconds=e2e_ms) if event else None,
            "e2e_ms": e2e_ms if event else None, "event": event, "timed_out": timed_out,
            "late": late, "submit_error": False}


def workload(slow_from, slow_to, slow_ms=12000, total=300):
    # One job per second, 3 s E2E, slower between slow_from and slow_to.
    return [job(s, slow_ms if slow_from <= s < slow_to else 3000) for s in range(total)]


class WorkerFailoverAnalysisTests(unittest.TestCase):
    def test_recovery_after_temporary_slowdown(self):
        kill = T0 + timedelta(seconds=120)
        result = awf.analyze(workload(118, 160), kill=kill, ready=kill + timedelta(seconds=25))
        recovery = result["recovery"]
        self.assertEqual("RECOVERED", recovery["state"])
        self.assertGreater(recovery["recovery_seconds_from_kill"], 30)
        self.assertLess(recovery["recovery_seconds_from_kill"], 90)
        self.assertEqual(25.0, result["replacement_ready_seconds"])
        self.assertEqual(result["overall"]["jobs"], result["overall"]["completed_on_time"])
        self.assertGreater(result["phases"]["during"]["e2e"]["p95_ms"], result["phases"]["before"]["e2e"]["p95_ms"])

    def test_no_degradation_is_reported_as_such(self):
        kill = T0 + timedelta(seconds=120)
        result = awf.analyze(workload(0, 0), kill=kill, ready=None)
        self.assertEqual("NO_DEGRADATION_OBSERVED", result["recovery"]["state"])
        self.assertEqual(0, result["phases"]["during"]["jobs"])

    def test_timeouts_and_missing_terminals_are_counted(self):
        jobs = workload(0, 0, total=200)
        jobs.append(job(150, 0, event="", timed_out=True))
        jobs.append(job(151, 40000, late=True, timed_out=True))
        counts = awf.analyze(jobs, kill=T0 + timedelta(seconds=120), ready=None)["overall"]
        self.assertEqual(2, counts["timed_out"])
        self.assertEqual(1, counts["late_completed"])
        self.assertEqual(1, counts["never_terminal"])


if __name__ == "__main__":
    unittest.main()
