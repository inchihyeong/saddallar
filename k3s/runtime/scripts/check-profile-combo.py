#!/usr/bin/env python3
"""App profile (k3s/ACTIVE_PROFILE) x Dev DB profile (CNPG environments/dev).

    check-profile-combo.py [--root REPO_ROOT]

Allowed combinations (Phase 6 D9):

    app \\ db   single    ha-async  ha-sync
    low-cost   OK        OK        OK
    ha         WARNING   OK        OK

WARNING (HA app on a single DB instance) is printed but does not fail: it is
a legitimate, if pointless, intermediate state. Unknown profiles, or a DB
kustomization that does not select exactly one overlay, fail (exit 1).
Run by ci-policy-check (every MR/push) and validate-cnpg.sh.
"""

import argparse
import re
import sys
from pathlib import Path

APP_PROFILES = ("low-cost", "ha")
DB_PROFILES = ("single", "ha-async", "ha-sync")
MATRIX = {
    ("low-cost", "single"): "OK",
    ("low-cost", "ha-async"): "OK",
    ("low-cost", "ha-sync"): "OK",
    ("ha", "single"): "WARNING",
    ("ha", "ha-async"): "OK",
    ("ha", "ha-sync"): "OK",
}
REASONS = {
    ("ha", "single"): "HA app replicas share one PostgreSQL instance; the DB stays a single point of failure.",
}
DB_KUSTOMIZATION = Path("k3s/database/cloudnative-pg/environments/dev/kustomization.yaml")


class ComboError(Exception):
    pass


def app_profile(root):
    value = (root / "k3s" / "ACTIVE_PROFILE").read_text(encoding="utf-8").strip()
    if value not in APP_PROFILES:
        raise ComboError(f"k3s/ACTIVE_PROFILE={value!r} is not one of {', '.join(APP_PROFILES)}")
    return value


def db_profile(root):
    text = (root / DB_KUSTOMIZATION).read_text(encoding="utf-8")
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    found = re.findall(r"overlays/([A-Za-z0-9_-]+)", code)
    if len(found) != 1:
        raise ComboError(f"{DB_KUSTOMIZATION} must select exactly one overlay; found {found}")
    if found[0] not in DB_PROFILES:
        raise ComboError(f"{DB_KUSTOMIZATION} selects unknown DB profile {found[0]!r}")
    return found[0]


def evaluate(root):
    app, db = app_profile(root), db_profile(root)
    return app, db, MATRIX[(app, db)], REASONS.get((app, db), "")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    args = parser.parse_args(argv)
    try:
        app, db, verdict, reason = evaluate(Path(args.root))
    except (ComboError, OSError) as exc:
        print(f"PROFILE-COMBO: FAIL({exc})", file=sys.stderr)
        return 1
    if verdict == "WARNING":
        print(f"\033[33mPROFILE-COMBO: WARNING app={app} db={db}: {reason}\033[0m")
    else:
        print(f"PROFILE-COMBO: OK app={app} db={db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
