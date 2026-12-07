#!/usr/bin/env python3
"""Rebuild a B1 metrics summary from saved artifacts without network access."""

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import importlib.util

spec = importlib.util.spec_from_file_location("run_b1_capacity", SCRIPT_DIR / "run-b1-capacity.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result_dir", help="existing tests/sre/results/<RUN_ID> directory")
    args = parser.parse_args(argv)
    try:
        summary = runner.rebuild_result_summary(args.result_dir)
    except runner.RunnerError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    print(f"B1 result {summary['run_id']}: {summary['run_status']}; updated metrics-summary.json")
    return 0 if summary["run_status"] == "PASS" else 1 if summary["run_status"] == "FAIL" else 2


if __name__ == "__main__":
    sys.exit(main())
