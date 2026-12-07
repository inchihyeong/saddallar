#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from flyway_schema_check import applied_state, evaluate, normalize, repo_migrations

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_MIGRATIONS = SCRIPT_DIR.parents[3] / "database" / "migrations"
FILES = ["V1__init.sql", "V2__b.sql", "V3__c.sql", "V202609111255__d.sql", "V202609251200__grant.sql"]


def repo(files=FILES):
    directory = tempfile.mkdtemp()
    for name in files:
        Path(directory, name).write_text("-- test\n")
    Path(directory, "R__view.sql").write_text("-- repeatable\n")
    return repo_migrations(directory)


def rows(*versions, failed=(), extra=()):
    out = []
    for rank, version in enumerate(versions, start=1):
        out.append({"installed_rank": rank, "version": version, "type": "SQL",
                    "script": f"V{version}__x.sql", "success": version not in failed})
    return out + list(extra)


def healthy():
    return {"in_recovery": False, "rows": rows("1", "2", "3", "202609111255", "202609251200")}


def codes(collected, repo_versions=None):
    problems, _ = evaluate(collected, repo_versions or repo())
    return {code for code, _ in problems}


class VersionTest(unittest.TestCase):
    def test_flyway_numeric_ordering(self):
        self.assertLess(normalize("3"), normalize("202609111255"))
        self.assertLess(normalize("1.2"), normalize("1.10"))
        self.assertEqual(normalize("1.0"), normalize("1"))
        self.assertEqual(normalize("1_2"), normalize("1.2"))

    def test_repository_parsing_ignores_repeatables_and_rejects_duplicates(self):
        self.assertEqual(5, len(repo()))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            repo(FILES + ["V3.0__dup.sql"])

    def test_real_repository_parses_and_contains_the_grant_migration(self):
        versions = repo_migrations(REPO_MIGRATIONS)
        self.assertIn(normalize("202609251200"), versions)
        self.assertEqual(normalize("202609251200"), max(versions))


class VerdictTest(unittest.TestCase):
    def test_equal_sets_pass(self):
        self.assertEqual(set(), codes(healthy()))

    def test_missing_versions_fail_with_the_retry_instruction(self):
        collected = healthy()
        collected["rows"] = collected["rows"][:3]
        problems, facts = evaluate(collected, repo())
        self.assertEqual(["missing"], [code for code, _ in problems])
        self.assertEqual(["202609111255", "202609251200"], facts["missing"])
        message = problems[0][1]
        self.assertIn("202609251200 (V202609251200__grant.sql)", message)
        self.assertIn("Run database-migrate in the pipeline that contains these migrations first, then retry this job.",
                      message)

    def test_database_ahead_fails_with_its_own_message(self):
        collected = healthy()
        collected["rows"] += rows("202610010000")[:1]
        collected["rows"][-1]["installed_rank"] = 99
        problems, facts = evaluate(collected, repo())
        self.assertEqual(["ahead"], [code for code, _ in problems])
        self.assertEqual(["202610010000"], facts["ahead"])
        self.assertIn("the database is AHEAD of the repository", problems[0][1])
        self.assertIn("Do not deploy it", problems[0][1])

    def test_failed_rows_fail(self):
        collected = {"in_recovery": False,
                     "rows": rows("1", "2", "3", "202609111255", "202609251200", failed=("202609251200",))}
        self.assertEqual({"failed-rows", "missing"}, codes(collected))

    def test_delete_and_baseline_rows(self):
        deleted = healthy()
        deleted["rows"].append({"installed_rank": 50, "version": "3", "type": "DELETE",
                                "script": "V3__c.sql", "success": True})
        self.assertEqual({"missing"}, codes(deleted))
        baseline = {"in_recovery": False, "rows": [
            {"installed_rank": 1, "version": "3", "type": "BASELINE", "script": "<< Flyway Baseline >>", "success": True},
            *rows("202609111255", "202609251200")]}
        applied, failed, marker = applied_state(baseline["rows"])
        self.assertEqual(normalize("3"), marker)
        self.assertEqual(set(), codes(baseline))

    def test_repeatable_rows_are_ignored(self):
        collected = healthy()
        collected["rows"].append({"installed_rank": 60, "version": None, "type": "SQL",
                                  "script": "R__view.sql", "success": True})
        self.assertEqual(set(), codes(collected))

    def test_unreadable_history_fails_and_explains_the_grant(self):
        problems, _ = evaluate({"collect_error": "collector Job did not return data: ERROR:  permission denied "
                                                  "for table flyway_schema_history"}, repo())
        self.assertEqual(["unreadable"], [code for code, _ in problems])
        self.assertIn("V202609251200__grant_monitor_read_flyway_history.sql", problems[0][1])

    def test_replica_read_fails(self):
        collected = healthy()
        collected["in_recovery"] = True
        self.assertEqual({"not-primary"}, codes(collected))

    def test_cli_exit_codes_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            migrations = Path(tmp, "migrations")
            migrations.mkdir()
            for name in FILES:
                Path(migrations, name).write_text("--\n")
            collected, report = Path(tmp, "c.json"), Path(tmp, "r.json")
            for payload, expected in ((healthy(), 0), ({"in_recovery": False, "rows": rows("1")}, 1)):
                collected.write_text(json.dumps(payload))
                result = subprocess.run(
                    [sys.executable, str(SCRIPT_DIR / "flyway_schema_check.py"), "--collected", str(collected),
                     "--migrations", str(migrations), "--report", str(report), "--label", "t"],
                    capture_output=True, text=True)
                self.assertEqual(expected, result.returncode, result.stdout)
            self.assertIn("SUMMARY: FAIL(missing)", result.stdout)
            self.assertEqual("FAIL", json.loads(report.read_text())["result"])


if __name__ == "__main__":
    unittest.main()
