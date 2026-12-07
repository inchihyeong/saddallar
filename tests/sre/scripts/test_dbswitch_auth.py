"""Offline tests for DB-SWITCH persistent auth state (no network, temp HOME)."""

import base64
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import b1_auth_state as auth  # noqa: E402

_spec = importlib.util.spec_from_file_location("write_db_switchover_auth", SCRIPT_DIR / "write-db-switchover.py")
writer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(writer)


def jwt(subject, ttl_seconds, marker="a"):
    def part(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'HS256'})}.{part({'sub': subject, 'exp': int(time.time()) + ttl_seconds, 'm': marker})}.c2ln"


class DbSwitchAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.home), "BASE_URL": "https://example.invalid"})
        self.env.start()
        for key in ("ACCESS_TOKEN", "REFRESH_TOKEN", "DBSWITCH_AUTH_STATE_FILE"):
            os.environ.pop(key, None)
        self.state = writer.dbswitch_auth_state_path()
        self.b1_state = auth.default_auth_state_path(self.home)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def seed(self, ttl, subject="42", refresh="refresh-old"):
        auth.persist_auth_state(jwt(subject, ttl), refresh, subject, self.state)

    def test_default_path_is_dbswitch_and_b1_state_is_refused(self):
        self.assertEqual(self.home / ".local/state/saddallar-sre/dbswitch-auth.json", self.state)
        with self.assertRaises(writer.SreInputError):
            writer.dbswitch_auth_state_path(str(self.b1_state))

    def test_long_ttl_uses_state_without_refresh(self):
        self.seed(ttl=1800)
        refresh = mock.Mock()
        token, source, refreshed = auth.ensure_fresh_access_token(
            "https://example.invalid", self.state, 600, refresh_fn=refresh)
        self.assertEqual(("STATE", False), (source, refreshed))
        refresh.assert_not_called()
        self.assertEqual(auth.load_auth_state(self.state)["access_token"], token)

    def test_short_ttl_refreshes_and_persists_rotated_pair(self):
        self.seed(ttl=60)
        new_access = jwt("42", 1800, marker="b")
        refresh = mock.Mock(return_value=(new_access, "refresh-new"))
        token, source, refreshed = auth.ensure_fresh_access_token(
            "https://example.invalid", self.state, 600, refresh_fn=refresh)
        refresh.assert_called_once_with("https://example.invalid", "refresh-old")
        self.assertEqual((new_access, "REFRESHED_STATE", True), (token, source, refreshed))
        stored = auth.load_auth_state(self.state)
        self.assertEqual(("refresh-new", new_access), (stored["refresh_token"], stored["access_token"]))
        self.assertEqual(0o600, self.state.stat().st_mode & 0o777)
        self.assertFalse(self.b1_state.exists())

    def test_refresh_with_different_subject_is_rejected_and_state_kept(self):
        self.seed(ttl=60)
        refresh = mock.Mock(return_value=(jwt("99", 1800), "refresh-new"))
        with self.assertRaises(auth.AuthStateError):
            auth.ensure_fresh_access_token("https://example.invalid", self.state, 600, refresh_fn=refresh)
        self.assertEqual("refresh-old", auth.load_auth_state(self.state)["refresh_token"])

    def test_refresh_failure_does_not_leak_tokens(self):
        self.seed(ttl=60, refresh="refresh-secret")
        refresh = mock.Mock(side_effect=auth.AuthRefreshError("refresh endpoint returned a non-200 status"))
        with self.assertRaises(auth.AuthStateError) as caught:
            auth.ensure_fresh_access_token("https://example.invalid", self.state, 600, refresh_fn=refresh)
        self.assertIn("TOKEN_REFRESH_FAILED", str(caught.exception))
        self.assertNotIn("refresh-secret", str(caught.exception))

    def test_refreshed_token_still_too_short_is_rejected(self):
        self.seed(ttl=60)
        refresh = mock.Mock(return_value=(jwt("42", 120), "refresh-new"))
        with self.assertRaises(auth.AuthStateError) as caught:
            auth.ensure_fresh_access_token("https://example.invalid", self.state, 600, refresh_fn=refresh)
        self.assertIn("TOKEN_TTL_INSUFFICIENT", str(caught.exception))

    def test_bootstrap_writes_only_the_dbswitch_state(self):
        os.environ["ACCESS_TOKEN"] = jwt("7", 1800)
        os.environ["REFRESH_TOKEN"] = "refresh-boot"
        args = writer.argparse.Namespace(auth_state_file=None)
        self.assertEqual(0, writer.bootstrap_auth(args))
        self.assertEqual("7", auth.load_auth_state(self.state)["subject"])
        self.assertFalse(self.b1_state.exists())
        # Second bootstrap leaves the existing state untouched.
        os.environ["ACCESS_TOKEN"] = jwt("8", 1800)
        self.assertEqual(0, writer.bootstrap_auth(args))
        self.assertEqual("7", auth.load_auth_state(self.state)["subject"])


if __name__ == "__main__":
    unittest.main()
