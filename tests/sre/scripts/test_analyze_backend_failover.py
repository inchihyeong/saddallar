"""Offline tests for analyze-backend-failover.py with synthetic k6 raw points."""

from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("analyze_backend_failover", SCRIPT_DIR / "analyze-backend-failover.py")
abf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(abf)

T0 = datetime(2026, 9, 27, 12, 0, tzinfo=timezone.utc)


def point(second, ms=20.0, status="200", error_code=None, phase="load", metric="http_req_duration"):
    tags = {"phase": phase, "status": status}
    if error_code:
        tags["error_code"] = error_code
    t = (T0 + timedelta(seconds=second)).isoformat()
    return json.dumps({"metric": metric, "type": "Point", "data": {"time": t, "value": ms, "tags": tags}})


def write_raw(lines):
    handle = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    handle.write("\n".join(lines) + "\n")
    handle.close()
    return Path(handle.name)


def timeline(action_s=60):
    at = lambda s: (T0 + timedelta(seconds=s)).isoformat()  # noqa: E731
    return {
        "mode": "delete", "action_utc": at(action_s), "target_pod": "backend-a", "replicas": 3,
        "initial_endpoints": "backend-a,backend-b,backend-c",
        "events": [
            {"utc": at(action_s + 1), "type": "endpoints", "ready": "backend-b,backend-c"},
            {"utc": at(action_s + 40), "type": "endpoints", "ready": "backend-b,backend-c,backend-d"},
        ],
    }


class BackendFailoverAnalysisTests(unittest.TestCase):
    def run_case(self, lines):
        path = write_raw(lines)
        try:
            tl = timeline()
            return abf.analyze(abf.load_requests(path), abf.timeline_marks(tl))
        finally:
            path.unlink()

    def steady(self, until=120):
        return [point(s + i / 10) for s in range(until) for i in range(10)]

    def test_error_burst_after_delete_then_recovery(self):
        lines = self.steady()
        lines += [point(60.2, status="502") for _ in range(4)]
        lines += [point(61.1, status="0", error_code="1211")]
        lines += [point(61.5, status="0", error_code="1050")]
        result = self.run_case(lines)
        self.assertEqual(6, result["errors_after_action"])
        self.assertEqual({"http_502": 4, "transport": 1, "timeout": 1}, result["error_classes_after_action"])
        self.assertEqual(1.0, result["routing"]["endpoint_removed_after_s"])
        self.assertEqual(40.0, result["routing"]["endpoints_restored_after_s"])
        self.assertEqual("RECOVERED", result["recovery"]["state"])
        self.assertEqual(2.0, result["recovery"]["recovered_after_s"])

    def test_second_error_wave_delays_recovery(self):
        lines = self.steady()
        lines += [point(60.2, status="502") for _ in range(4)]
        lines += [point(100.5, status="0", error_code="1050") for _ in range(3)]
        result = self.run_case(lines)
        self.assertEqual(2, result["error_window"]["seconds_with_errors"])
        self.assertEqual("RECOVERED", result["recovery"]["state"])
        self.assertEqual(41.0, result["recovery"]["recovered_after_s"])

    def test_no_errors_is_no_impact(self):
        result = self.run_case(self.steady())
        self.assertEqual(0, result["errors_after_action"])
        self.assertEqual("NO_IMPACT", result["recovery"]["state"])

    def test_setup_and_other_metrics_are_ignored(self):
        lines = self.steady() + [point(61, status="401", phase="setup"), point(61, metric="http_reqs")]
        self.assertEqual(0, self.run_case(lines)["errors_after_action"])

    def test_rollout_marks_use_all_initial_endpoints(self):
        tl = timeline()
        tl.update(mode="rollout", target_pod="")
        tl["events"] = [
            {"utc": (T0 + timedelta(seconds=65)).isoformat(), "type": "endpoints", "ready": "backend-a,backend-b,backend-c,backend-d"},
            {"utc": (T0 + timedelta(seconds=70)).isoformat(), "type": "endpoints", "ready": "backend-b,backend-c,backend-d"},
            {"utc": (T0 + timedelta(seconds=150)).isoformat(), "type": "endpoints", "ready": "backend-d,backend-e,backend-f"},
        ]
        marks = abf.timeline_marks(tl)
        self.assertEqual(T0 + timedelta(seconds=70), marks["first_endpoint_removed_utc"])
        self.assertEqual(T0 + timedelta(seconds=150), marks["endpoints_restored_utc"])


if __name__ == "__main__":
    unittest.main()
