#!/usr/bin/env python3
"""Offline tests for check-profile-combo.py (every cell of the D9 matrix)."""

import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("check-profile-combo.py")
spec = importlib.util.spec_from_file_location("combo", SCRIPT)
combo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(combo)
REPO_ROOT = Path(__file__).resolve().parents[3]


def tree(app, db_resources):
    root = Path(tempfile.mkdtemp())
    (root / "k3s").mkdir()
    (root / "k3s" / "ACTIVE_PROFILE").write_text(app + "\n")
    path = root / combo.DB_KUSTOMIZATION
    path.parent.mkdir(parents=True)
    path.write_text("kind: Kustomization\n# overlays/single is only mentioned here\nresources:\n"
                    + "".join(f"  - ../../overlays/{name}\n" for name in db_resources))
    return root


def run(root):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = combo.main(["--root", str(root)])
    return code, out.getvalue() + err.getvalue()


class ProfileComboTest(unittest.TestCase):
    def test_every_cell_of_the_matrix(self):
        expected = {
            ("low-cost", "single"): (0, "OK"), ("low-cost", "ha-async"): (0, "OK"),
            ("low-cost", "ha-sync"): (0, "OK"), ("ha", "ha-async"): (0, "OK"),
            ("ha", "ha-sync"): (0, "OK"), ("ha", "single"): (0, "WARNING"),
        }
        self.assertEqual(set(expected), {(a, d) for a in combo.APP_PROFILES for d in combo.DB_PROFILES})
        for (app, db), (code, verdict) in expected.items():
            got_code, output = run(tree(app, [db]))
            self.assertEqual(code, got_code, (app, db, output))
            self.assertIn(f"PROFILE-COMBO: {verdict} app={app} db={db}", output)

    def test_warning_names_the_reason_but_does_not_fail(self):
        code, output = run(tree("ha", ["single"]))
        self.assertEqual(0, code)
        self.assertIn("single point of failure", output)

    def test_unknown_or_ambiguous_profiles_fail(self):
        for app, resources, message in (
            ("medium", ["ha-sync"], "ACTIVE_PROFILE"),
            ("", ["ha-sync"], "ACTIVE_PROFILE"),
            ("low-cost", ["ha-quorum"], "unknown DB profile"),
            ("low-cost", [], "exactly one overlay"),
            ("low-cost", ["single", "ha-sync"], "exactly one overlay"),
        ):
            code, output = run(tree(app, resources))
            self.assertEqual(1, code, (app, resources))
            self.assertIn("PROFILE-COMBO: FAIL(", output)
            self.assertIn(message, output)

    def test_missing_file_fails(self):
        root = tree("low-cost", ["single"])
        (root / "k3s" / "ACTIVE_PROFILE").unlink()
        self.assertEqual(1, run(root)[0])

    def test_repository_combination_is_allowed(self):
        code, output = run(REPO_ROOT)
        self.assertEqual(0, code, output)

    def test_wired_into_ci_policy_and_cnpg_validation(self):
        policy = (REPO_ROOT / ".gitlab" / "ci-policy.yml").read_text(encoding="utf-8")
        cnpg = (REPO_ROOT / "k3s/database/cloudnative-pg/scripts/validate-cnpg.sh").read_text(encoding="utf-8")
        self.assertIn("python3 k3s/runtime/scripts/check-profile-combo.py", policy)
        self.assertIn("python3 k3s/runtime/scripts/test-profile-combo.py", policy)
        self.assertIn('check-profile-combo.py" --root "${ROOT_DIR}"', cnpg)


if __name__ == "__main__":
    unittest.main()
