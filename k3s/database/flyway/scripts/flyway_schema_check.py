#!/usr/bin/env python3
"""Read-only verdict: live flyway_schema_history vs repository migrations.

PASS only when the set of successfully applied versioned migrations equals
the set of V*__*.sql files in database/migrations and no row has
success=false. Input is the JSON the shared collector read as
saddallar_monitor; this module never talks to PostgreSQL itself.
"""

import argparse
import json
import re
import sys
from pathlib import Path

MIGRATION_FILE = re.compile(r"^V(?P<version>[0-9]+(?:[._][0-9]+)*)__.+\.sql$")
GRANT_MIGRATION = "V202609251200__grant_monitor_read_flyway_history.sql"


def normalize(version):
    """Flyway version order: numeric parts, '.' or '_' separated, trailing zeros ignored."""
    parts = [int(part) for part in re.split(r"[._]", str(version).strip())]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def display(version_key):
    return ".".join(str(part) for part in version_key)


def repo_migrations(directory):
    versions = {}
    for path in sorted(Path(directory).iterdir()):
        match = MIGRATION_FILE.match(path.name)
        if match:
            key = normalize(match.group("version"))
            if key in versions:
                raise ValueError(f"duplicate migration version {display(key)}: {versions[key]} and {path.name}")
            versions[key] = path.name
    if not versions:
        raise ValueError(f"no versioned migrations found in {directory}")
    return versions


def applied_state(rows):
    """Return (applied successful versions, failed rows) from history rows in rank order."""
    applied, failed, baseline = {}, [], None
    for row in sorted(rows, key=lambda r: r.get("installed_rank", 0)):
        version, kind = row.get("version"), str(row.get("type") or "").upper()
        if version is None:
            continue  # repeatable migrations and schema markers carry no version
        key = normalize(version)
        if row.get("success") is not True:
            failed.append(f"{display(key)} ({row.get('script')})")
            continue
        if kind == "DELETE":
            applied.pop(key, None)
        elif kind == "BASELINE":
            baseline = key if baseline is None or key > baseline else baseline
        else:
            applied[key] = row.get("script")
    return applied, failed, baseline


def evaluate(collected, repo):
    """Return (problems, facts). problems is a list of (code, message)."""
    problems = []
    if "collect_error" in collected:
        message = f"could not read flyway_schema_history: {collected['collect_error']}"
        if "permission denied" in collected["collect_error"]:
            message += (f"\n  saddallar_monitor has no SELECT on flyway_schema_history yet: "
                        f"run database-migrate with {GRANT_MIGRATION} first.")
        return [("unreadable", message)], {}
    if collected.get("in_recovery") is not False:
        problems.append(("not-primary", "the collector did not read the primary (pg_is_in_recovery() is not false)"))

    applied, failed, baseline = applied_state(collected.get("rows") or [])
    covered = set(applied)
    if baseline is not None:
        covered |= {key for key in repo if key <= baseline}
    missing = sorted(set(repo) - covered)
    ahead = sorted(set(applied) - set(repo))

    if failed:
        problems.append(("failed-rows", "flyway_schema_history has failed migration rows (success=false): "
                         + ", ".join(failed)
                         + "\n  Inspect the history and fix it with a new migration or a reviewed "
                           "flyway repair. Nothing was deployed."))
    if missing:
        problems.append(("missing", f"the database is missing {len(missing)} migration(s) from the repository: "
                         + ", ".join(f"{display(k)} ({repo[k]})" for k in missing)
                         + "\n  Run database-migrate in the pipeline that contains these migrations first, "
                           "then retry this job."))
    if ahead:
        problems.append(("ahead", "the database is AHEAD of the repository: applied version(s) not in "
                         "database/migrations: "
                         + ", ".join(f"{display(k)} ({applied[k]})" for k in ahead)
                         + "\n  This commit is older than the live schema, or a migration file was removed or "
                           "renamed. Do not deploy it; check that it is the latest Dev and whether a migration "
                           "was reverted. A human decides the fix."))
    facts = {
        "repo_latest": display(max(repo)),
        "db_latest_successful": display(max(applied)) if applied else None,
        "missing": [display(k) for k in missing],
        "ahead": [display(k) for k in ahead],
        "failed_rows": failed,
    }
    return problems, facts


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--collected", required=True)
    parser.add_argument("--migrations", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--label", default="schema-check")
    args = parser.parse_args(argv)

    collected = json.loads(Path(args.collected).read_text(encoding="utf-8"))
    try:
        repo = repo_migrations(args.migrations)
        problems, facts = evaluate(collected, repo)
    except ValueError as exc:
        problems, facts = [("repository", str(exc))], {}
    report = {
        "label": args.label,
        "result": "FAIL" if problems else "PASS",
        "failed": [code for code, _ in problems],
        **facts,
    }
    Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"Flyway schema version check ({args.label}): repo latest={facts.get('repo_latest')}, "
          f"DB latest successful={facts.get('db_latest_successful')}")
    for code, message in problems:
        print(f"FAIL[{code}]: {message}")
    print(f"SUMMARY: FAIL({','.join(report['failed'])})" if problems else "SUMMARY: PASS")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
