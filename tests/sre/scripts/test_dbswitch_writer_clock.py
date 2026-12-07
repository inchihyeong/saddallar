"""Scheduling-delay clock handling for the DB-SWITCH writer and reconciler (offline)."""

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import sys
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPT_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


writer = load("write_db_switchover_clock", "write-db-switchover.py")
reconciler = load("reconcile_db_switchover_clock", "reconcile-db-switchover.py")


class SchedulingDelayClockTests(unittest.TestCase):
    def test_delay_uses_monotonic_even_when_wall_clock_lags(self):
        chat_writer = writer.ChatWriter.__new__(writer.ChatWriter)
        chat_writer.origin = None
        start_wall = datetime(2026, 9, 27, 9, 31, 28, tzinfo=timezone.utc)
        chat_writer.set_origin(1000.0, start_wall)
        intended = start_wall + timedelta(seconds=180)
        # Wall clock slewed 10 ms behind; monotonic says the send was 2 ms late.
        actual_wall = intended - timedelta(milliseconds=10)
        self.assertEqual(2.0, chat_writer.delay_ms(intended, actual_wall, 1000.0 + 180.002))

    def test_delay_falls_back_to_wall_clock_without_origin(self):
        chat_writer = writer.ChatWriter.__new__(writer.ChatWriter)
        chat_writer.origin = None
        intended = datetime(2026, 9, 27, tzinfo=timezone.utc)
        self.assertEqual(5.0, chat_writer.delay_ms(intended, intended + timedelta(milliseconds=5), None))

    def test_reconciler_tolerates_small_negative_clock_jitter_only(self):
        self.assertEqual(50.0, reconciler.SCHEDULING_CLOCK_TOLERANCE_MS)


if __name__ == "__main__":
    unittest.main()
