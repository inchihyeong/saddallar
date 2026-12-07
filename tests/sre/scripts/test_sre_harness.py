#!/usr/bin/env python3
"""Synthetic, no-network tests for the SRE harness safety and analysis code."""

import base64
import http.client
import importlib.util
import json
import os
import re
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch


SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import sre_safety
import b1_auth_state


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPT_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


recovery = load_module("analyze_backend_recovery", "analyze-backend-recovery.py")
writer = load_module("write_db_switchover", "write-db-switchover.py")
reconciler = load_module("reconcile_db_switchover", "reconcile-db-switchover.py")
b1_runner = load_module("run_b1_capacity", "run-b1-capacity.py")
b1_campaign = load_module("run_b1_campaign", "run-b1-campaign.py")
bootstrap_b1_auth = load_module("bootstrap_b1_auth", "bootstrap-b1-auth.py")

BASE = datetime(2026, 9, 25, 12, 0, tzinfo=timezone.utc)


def jwt_with_exp(exp):
    def segment(value):
        return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")

    header = segment(b'{"alg":"HS256","typ":"JWT"}')
    payload = segment((f'{{"exp":{exp}}}').encode("ascii"))
    return f"{header}.{payload}.{segment(b'synthetic-signature')}"


def jwt_with_subject_and_exp(subject, exp):
    def segment(value):
        return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")

    header = segment(b'{"alg":"HS256","typ":"JWT"}')
    payload = segment(json.dumps({"sub": str(subject), "exp": exp}).encode("utf-8"))
    return f"{header}.{payload}.{segment(b'synthetic-signature')}"


def write_campaign_env(path, access_token, refresh_token="synthetic-refresh"):
    path.write_text("\n".join((
        "BASE_URL=https://staging.example.test",
        "SRE_ALLOW_PROD=",
        "EXPECTED_HOST=",
        f"ACCESS_TOKEN={access_token}",
        f"REFRESH_TOKEN={refresh_token}",
        "SRE_TEST_USER_EMAIL=b1@example.test",
        "SRE_SYSTEM_PROFILE=low-cost",
        "HTTP_TIMEOUT=10s",
        "TOKEN_SAFETY_MARGIN=60s",
    )), encoding="utf-8")


class SafetyTests(unittest.TestCase):
    def test_duration_parser_examples_and_invalid_input(self):
        self.assertEqual(60, sre_safety.parse_duration_seconds("60s"))
        self.assertEqual(90, sre_safety.parse_duration_seconds("90s"))
        self.assertEqual(180, sre_safety.parse_duration_seconds("3m"))
        for value in ("", "abc", "0s", "1:00", "1mgarbage"):
            with self.subTest(value=value), self.assertRaises(sre_safety.SreInputError):
                sre_safety.parse_duration_seconds(value)

    def test_jwt_exp_ttl_and_malformed_tokens(self):
        valid = jwt_with_exp(1300)
        self.assertEqual(1300, sre_safety.decode_jwt_exp(valid))
        self.assertEqual(1300, sre_safety.require_token_ttl(valid, 200, 60, now_epoch=1000))
        with self.assertRaises(sre_safety.SreInputError):
            sre_safety.require_token_ttl(valid, 250, 60, now_epoch=1000)
        for token in ("not-a-jwt", "a.%%%.c2ln", "e30.e30.c2ln", "e30.e30."):
            with self.subTest(token=token), self.assertRaises(sre_safety.SreInputError):
                sre_safety.decode_jwt_exp(token)

    def test_production_guard_and_https(self):
        with self.assertRaises(sre_safety.SreInputError):
            sre_safety.validate_base_url("https://api.saddallar.site")
        with self.assertRaises(sre_safety.SreInputError):
            sre_safety.validate_base_url("https://api.saddallar.site.")
        self.assertEqual(
            "https://api.saddallar.site",
            sre_safety.validate_base_url("https://api.saddallar.site", allow_prod="true"),
        )
        self.assertEqual(
            "https://staging.example.test",
            sre_safety.validate_base_url("https://staging.example.test"),
        )
        with self.assertRaises(sre_safety.SreInputError):
            sre_safety.validate_base_url("http://staging.example.test")
        with self.assertRaises(sre_safety.SreInputError):
            sre_safety.validate_base_url("https://staging.example.test", expected_host="other.example.test")


class SourceContractTests(unittest.TestCase):
    def test_capacity_check_metric_is_tagged_as_load(self):
        source = (SCRIPT_DIR.parent / "k6" / "backend-capacity.js").read_text(encoding="utf-8")
        self.assertRegex(
            source,
            re.compile(
                r"check\(response,\s*\{\s*"
                r"'HTTP 200 with valid 20-chat page and hasNext':\s*\(\)\s*=>\s*requestSucceeded,\s*"
                r"\},\s*\{\s*phase:\s*'load'\s*\}\s*\);",
                re.DOTALL,
            ),
        )

    def test_capacity_jwt_ttl_guard_runs_once_during_setup(self):
        source = (SCRIPT_DIR.parent / "k6" / "backend-capacity.js").read_text(encoding="utf-8")
        setup_at = source.index("export function setup()")
        ttl_check_at = source.index("requireJwtTtl(accessToken, requiredTokenTtlMs)")
        fixture_check_at = source.index("verifyB1Fixture(", setup_at)
        self.assertEqual(1, source.count("requireJwtTtl("))
        self.assertGreater(ttl_check_at, setup_at)
        self.assertLess(ttl_check_at, fixture_check_at)


class AuthStateTests(unittest.TestCase):
    def test_bootstrap_from_env_creates_private_state_without_printing_credentials(self):
        access = jwt_with_subject_and_exp("b1-user-42", 4102444800)
        refresh = "synthetic-refresh-bootstrap"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            env_file = root / ".env.b1"
            env_file.write_text(
                f"ACCESS_TOKEN={access}\nREFRESH_TOKEN={refresh}\n",
                encoding="utf-8",
            )
            state_path = root / "private" / "b1-auth.json"
            stdout, stderr = StringIO(), StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                result = bootstrap_b1_auth.main([
                    "--env-file", str(env_file), "--auth-state-file", str(state_path),
                ])
            self.assertEqual(0, result)
            state = b1_auth_state.load_auth_state(state_path)
            self.assertEqual((access, refresh, "b1-user-42"), (
                state["access_token"], state["refresh_token"], state["subject"],
            ))
            self.assertEqual(0o700, stat.S_IMODE(state_path.parent.stat().st_mode))
            self.assertEqual(0o600, stat.S_IMODE(state_path.stat().st_mode))
            self.assertNotIn(access, stdout.getvalue() + stderr.getvalue())
            self.assertNotIn(refresh, stdout.getvalue() + stderr.getvalue())

    def test_valid_state_wins_over_stale_env_credentials(self):
        current_access = jwt_with_subject_and_exp("42", 4102444800)
        stale_access = jwt_with_subject_and_exp("other-user", 4102444700)
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "private" / "b1-auth.json"
            b1_auth_state.persist_auth_state(current_access, "refresh-current", "42", state_path)
            result = b1_auth_state.resolve_auth_credentials(
                state_path,
                env_access=stale_access,
                env_refresh="refresh-stale",
            )
        self.assertEqual("STATE", result["auth_source"])
        self.assertEqual(current_access, result["access_token"])
        self.assertEqual("refresh-current", result["refresh_token"])

    def test_existing_corrupt_insecure_or_subject_mismatched_state_fails_closed(self):
        valid_access = jwt_with_subject_and_exp("42", 4102444800)
        stale_env = jwt_with_subject_and_exp("43", 4102444800)
        for case in ("json", "mode", "subject"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp_dir:
                path = Path(temp_dir) / "private" / "b1-auth.json"
                b1_auth_state.persist_auth_state(valid_access, "refresh-good", "42", path)
                if case == "json":
                    path.write_text("{truncated", encoding="utf-8")
                    path.chmod(0o600)
                elif case == "mode":
                    path.chmod(0o640)
                else:
                    document = json.loads(path.read_text(encoding="utf-8"))
                    document["subject"] = "43"
                    path.write_text(json.dumps(document), encoding="utf-8")
                    path.chmod(0o600)
                with self.assertRaisesRegex(b1_auth_state.AuthStateInvalidError, "AUTH_STATE_INVALID"):
                    b1_auth_state.resolve_auth_credentials(
                        path, env_access=stale_env, env_refresh="refresh-fallback",
                    )

    def test_insecure_state_directory_and_results_artifact_path_are_rejected(self):
        access = jwt_with_subject_and_exp("42", 4102444800)
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "private" / "b1-auth.json"
            b1_auth_state.persist_auth_state(access, "refresh-good", "42", path)
            path.parent.chmod(0o755)
            with self.assertRaisesRegex(b1_auth_state.AuthStateInvalidError, "directory permissions"):
                b1_auth_state.load_auth_state(path)
        results_path = (
            Path(b1_auth_state.__file__).resolve().parents[3]
            / "tests" / "sre" / "results" / "should-never-store-auth.json"
        )
        with self.assertRaisesRegex(b1_auth_state.AuthStateInvalidError, "cannot be stored under experiment results"):
            b1_auth_state.normalized_auth_state_path(results_path)

    def test_atomic_state_update_uses_same_directory_private_temp_and_replace(self):
        access = jwt_with_subject_and_exp("42", 4102444800)
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "private" / "b1-auth.json"
            replace_calls = []

            def observed_replace(source, destination):
                replace_calls.append((Path(source).parent, Path(destination), stat.S_IMODE(Path(source).stat().st_mode)))
                os.replace(source, destination)

            b1_auth_state.persist_auth_state(
                access, "refresh-atomic", "42", path, replace_fn=observed_replace,
            )
            self.assertEqual([(path.parent, path, 0o600)], replace_calls)
            self.assertEqual("refresh-atomic", b1_auth_state.load_auth_state(path)["refresh_token"])


class B1RunnerTests(unittest.TestCase):
    def test_env_file_is_authoritative_for_b1_identity_and_config(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_file = Path(temp_dir) / ".env.b1"
            env_file.write_text(
                "\n".join((
                    "BASE_URL=https://staging.example.test",
                    "ACCESS_TOKEN=fresh-file-token",
                    "SRE_TEST_USER_EMAIL=b1-file@example.test",
                    "SRE_SYSTEM_PROFILE=low-cost",
                    "RATE=5",
                    "PROMETHEUS_URL=http://prom-file.example.test",
                )),
                encoding="utf-8",
            )
            values = b1_runner.effective_values(
                env_file,
                {
                    "BASE_URL": "https://ambient.example.test",
                    "ACCESS_TOKEN": "stale-ambient-token",
                    "SRE_TEST_USER_EMAIL": "wrong-user@example.test",
                    "SRE_SYSTEM_PROFILE": "ha",
                    "RATE": "999",
                    "PROMETHEUS_URL": "http://prom-override.example.test",
                },
            )
        self.assertEqual("https://staging.example.test", values["BASE_URL"])
        self.assertEqual("fresh-file-token", values["ACCESS_TOKEN"])
        self.assertEqual("b1-file@example.test", values["SRE_TEST_USER_EMAIL"])
        self.assertEqual("low-cost", values["SRE_SYSTEM_PROFILE"])
        self.assertEqual("5", values["RATE"])
        self.assertEqual("http://prom-override.example.test", values["PROMETHEUS_URL"])

    def test_campaign_current_token_override_reaches_single_runner_config(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_file = Path(temp_dir) / ".env.b1"
            old_token = jwt_with_subject_and_exp("42", 4102444800)
            current_token = jwt_with_subject_and_exp("42", 4102444900)
            write_campaign_env(env_file, old_token)
            values = b1_runner.effective_values(env_file, {
                "ACCESS_TOKEN": "stale-ambient-token",
                "SRE_B1_CURRENT_ACCESS_TOKEN": current_token,
            })
            config, _ = b1_runner.build_config(
                SimpleNamespace(run_id="B1-current-token-test", rate="1", duration="60s"), values,
            )
            child_env = b1_runner.build_k6_environment(config, {"PATH": "/mock/bin"})
        self.assertEqual(current_token, values["ACCESS_TOKEN"])
        self.assertEqual(current_token, child_env["ACCESS_TOKEN"])
        self.assertNotIn("stale-ambient-token", child_env.values())

    def test_cookie_refresh_uses_existing_contract_and_rotated_set_cookie(self):
        access_token = "synthetic-access-token"
        refresh_token = "synthetic-refresh-token"
        received = {}

        class FakeHeaders:
            def get_all(self, name):
                self.assert_name = name
                return [
                    "refreshToken=rotated-refresh-token; Path=/api/v1/auth; "
                    "Max-Age=1209600; HttpOnly; SameSite=Lax; Secure",
                ]

        class FakeResponse:
            headers = FakeHeaders()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def getcode(self):
                return 200

            def read(self, limit):
                received["body_limit"] = limit
                return json.dumps({"accessToken": access_token}).encode("utf-8")

        class FakeOpener:
            def open(self, request, timeout):
                received["url"] = request.full_url
                received["method"] = request.get_method()
                received["cookie"] = request.get_header("Cookie")
                received["timeout"] = timeout
                return FakeResponse()

        def opener_factory(*handlers):
            received["handler_count"] = len(handlers)
            return FakeOpener()

        result = b1_campaign.refresh_auth_tokens(
            "https://staging.example.test", refresh_token, opener_factory=opener_factory,
        )
        self.assertEqual((access_token, "rotated-refresh-token"), result)
        self.assertEqual("https://staging.example.test/api/v1/auth/refresh", received["url"])
        self.assertEqual("POST", received["method"])
        self.assertEqual(f"refreshToken={refresh_token}", received["cookie"])
        self.assertEqual(10, received["timeout"])

    def test_ttl_sufficient_keeps_existing_access_token_without_refresh(self):
        token = jwt_with_subject_and_exp("42", 10000)
        result = b1_campaign.ensure_fresh_access_token(
            token, "refresh", base_url="https://staging.example.test",
            required_seconds=300, safety_margin_seconds=60,
            refresh_client=lambda *_: self.fail("refresh must not be called"), now_epoch=1000,
        )
        self.assertEqual((token, "refresh", False, False), result)

    def test_single_runner_bootstraps_and_skips_refresh_when_ttl_is_sufficient(self):
        access = jwt_with_subject_and_exp("42", 10000)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            env_file = root / ".env.b1"
            write_campaign_env(env_file, access, "refresh-A")
            state_path = root / "private" / "b1-auth.json"
            args = SimpleNamespace(
                env_file=str(env_file), rate="1", duration="60s", run_id="B1-auth-fresh",
                auth_state_file=str(state_path),
            )
            values = b1_runner.effective_values(env_file, {})
            config, metadata = b1_runner.prepare_auth_for_run(
                args, values, b1_runner.parse_env_file(env_file), {}, now_epoch=1000,
                refresh_client=lambda *_: self.fail("fresh access token must not refresh"),
            )
            state = b1_auth_state.load_auth_state(state_path)
        self.assertEqual(access, config["ACCESS_TOKEN"])
        self.assertEqual("ENV_BOOTSTRAP", metadata["auth_source"])
        self.assertFalse(metadata["token_refresh_attempted"])
        self.assertTrue(metadata["auth_state_updated"])
        self.assertEqual("refresh-A", state["refresh_token"])

    def test_single_runner_refreshes_and_persists_rotation_before_load(self):
        old_access = jwt_with_subject_and_exp("42", 1100)
        new_access = jwt_with_subject_and_exp("42", 10000)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state_path = root / "private" / "b1-auth.json"
            b1_auth_state.persist_auth_state(old_access, "refresh-A", "42", state_path)
            env_file = root / ".env.b1"
            write_campaign_env(env_file, jwt_with_subject_and_exp("stale", 10000), "stale-refresh")
            args = SimpleNamespace(
                env_file=str(env_file), rate="1", duration="60s", run_id="B1-auth-refresh",
                auth_state_file=str(state_path),
            )
            values = b1_runner.effective_values(env_file, {})
            refresh_inputs = []

            def fake_refresh(base_url, refresh_token):
                refresh_inputs.append((base_url, refresh_token))
                return new_access, "refresh-B"

            config, metadata = b1_runner.prepare_auth_for_run(
                args, values, b1_runner.parse_env_file(env_file), {},
                now_epoch=1000, refresh_client=fake_refresh,
            )
            persisted = b1_auth_state.load_auth_state(state_path)
        self.assertEqual([("https://staging.example.test", "refresh-A")], refresh_inputs)
        self.assertEqual(new_access, config["ACCESS_TOKEN"])
        self.assertEqual("refresh-B", persisted["refresh_token"])
        self.assertTrue(metadata["token_refresh_attempted"])
        self.assertTrue(metadata["token_refresh_succeeded"])
        self.assertTrue(metadata["auth_state_updated"])

    def test_single_runner_state_persistence_failure_prevents_all_load_activity(self):
        old_access = jwt_with_subject_and_exp("42", 1001)
        new_access = jwt_with_subject_and_exp("42", 4102444800)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state_path = root / "private" / "b1-auth.json"
            b1_auth_state.persist_auth_state(old_access, "refresh-A", "42", state_path)
            env_file = root / ".env.b1"
            write_campaign_env(env_file, old_access, "refresh-A")
            args = SimpleNamespace(
                env_file=str(env_file), rate="1", duration="60s", run_id="B1-auth-write-fail",
                auth_state_file=str(state_path), prometheus_url=None, prometheus_step="15s",
                allow_without_prometheus=False,
            )
            external_calls = []
            with patch.object(
                b1_runner, "persist_auth_state",
                side_effect=b1_auth_state.AuthStatePersistError("TOKEN_STATE_PERSIST_FAILED: synthetic"),
            ):
                with self.assertRaisesRegex(b1_runner.RunnerError, "TOKEN_STATE_PERSIST_FAILED"):
                    b1_runner.execute_run(
                        args,
                        process_env={"PATH": "/mock/bin"},
                        refresh_client=lambda *_: (new_access, "refresh-B"),
                        fetch_json=lambda *_: external_calls.append("prometheus"),
                        process_runner=lambda *_args, **_kwargs: external_calls.append("k6"),
                        binary_finder=lambda _name: "/mock/binary",
                        results_root=root / "results",
                    )
            self.assertEqual([], external_calls)

    def test_campaign_rotation_persists_chain_across_process_restart(self):
        access_a = jwt_with_subject_and_exp("42", 1100)
        access_b = jwt_with_subject_and_exp("42", 1900)
        access_c = jwt_with_subject_and_exp("42", 2700)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            env_file = root / ".env.b1"
            write_campaign_env(env_file, access_a, "refresh-A")
            state_path = root / "private" / "b1-auth.json"
            clock = [1000.0]
            refresh_inputs = []
            seen_tokens = []

            def fake_refresh(_base_url, refresh_token):
                refresh_inputs.append(refresh_token)
                if refresh_token == "refresh-A":
                    return access_b, "refresh-B"
                if refresh_token == "refresh-B":
                    return access_c, "refresh-C"
                self.fail("unexpected refresh token in synthetic campaign")

            def fake_runner(command, **_kwargs):
                run_id = command[command.index("--run-id") + 1]
                seen_tokens.append(command[command.index("--auth-state-file") + 1])
                result_dir = root / run_id
                result_dir.mkdir()
                (result_dir / "metrics-summary.json").write_text(json.dumps({
                    "run_status": "PASS", "stop_reasons": [],
                    "k6": {"nonzero_exit": False, "dropped_iterations": 0, "client_failure_count": 0},
                }), encoding="utf-8")
                if run_id.endswith("r1"):
                    clock[0] += 800
                elif run_id.endswith("r2"):
                    clock[0] += 100
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            args = SimpleNamespace(
                env_file=str(env_file), rates="1,2", duration="60s", cooldown=0,
                run_id_prefix="B1-chain-first", prometheus_url=None, prometheus_step="15s",
                allow_without_prometheus=False, auth_state_file=str(state_path),
            )
            result = b1_campaign.run_campaign(
                args, process_runner=fake_runner, refresh_client=fake_refresh,
                epoch_clock=lambda: clock[0], sleep_fn=lambda _seconds: None,
                results_root=root, parent_env={"PATH": "/mock/bin"},
            )
            persisted = b1_auth_state.load_auth_state(state_path)
            self.assertEqual(0, result)
            self.assertEqual(["refresh-A", "refresh-B"], refresh_inputs)
            self.assertEqual((access_c, "refresh-C"), (persisted["access_token"], persisted["refresh_token"]))

            # Simulate a new Python campaign process. Old env credentials are stale;
            # the persistent C credential is the only token passed to the runner.
            second_args = SimpleNamespace(
                env_file=str(env_file), rates="3", duration="60s", cooldown=0,
                run_id_prefix="B1-chain-restart", prometheus_url=None, prometheus_step="15s",
                allow_without_prometheus=False, auth_state_file=str(state_path),
            )
            restarted_tokens = []

            def restarted_runner(command, **kwargs):
                restarted_tokens.append(kwargs["env"][b1_campaign.CAMPAIGN_ACCESS_TOKEN_ENV])
                run_id = command[command.index("--run-id") + 1]
                result_dir = root / run_id
                result_dir.mkdir()
                (result_dir / "metrics-summary.json").write_text(json.dumps({
                    "run_status": "PASS", "stop_reasons": [],
                    "k6": {"nonzero_exit": False, "dropped_iterations": 0, "client_failure_count": 0},
                }), encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            result = b1_campaign.run_campaign(
                second_args, process_runner=restarted_runner,
                refresh_client=lambda *_: self.fail("persisted fresh token must not refresh"),
                epoch_clock=lambda: clock[0], sleep_fn=lambda _seconds: None,
                results_root=root, parent_env={"PATH": "/mock/bin"},
            )
        self.assertEqual(0, result)
        self.assertEqual([access_c], restarted_tokens)

    def test_campaign_persistence_failure_records_risk_and_never_launches_runner(self):
        access_a = jwt_with_subject_and_exp("42", 1100)
        access_b = jwt_with_subject_and_exp("42", 10000)
        refresh_a = "refresh-A-secret"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            env_file = root / ".env.b1"
            write_campaign_env(env_file, access_a, refresh_a)
            state_path = root / "private" / "b1-auth.json"
            args = SimpleNamespace(
                env_file=str(env_file), rates="1", duration="60s", cooldown=0,
                run_id_prefix="B1-persist-failure", prometheus_url=None, prometheus_step="15s",
                allow_without_prometheus=False, auth_state_file=str(state_path),
            )
            launched = []
            stdout, stderr = StringIO(), StringIO()
            with patch.object(
                b1_campaign, "persist_auth_state",
                side_effect=b1_auth_state.AuthStatePersistError("synthetic persistence failure"),
            ):
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    result = b1_campaign.run_campaign(
                        args,
                        process_runner=lambda *_args, **_kwargs: launched.append(True),
                        refresh_client=lambda *_: (access_b, "refresh-B-secret"),
                        epoch_clock=lambda: 1000,
                        results_root=root,
                        parent_env={"PATH": "/mock/bin"},
                    )
            artifact = json.loads((root / "B1-persist-failure-r1" / "metrics-summary.json").read_text())
        self.assertEqual(2, result)
        self.assertEqual([], launched)
        self.assertEqual(["TOKEN_STATE_PERSIST_FAILED"], artifact["stop_reasons"])
        self.assertTrue(artifact["token_state_risk"])
        self.assertNotIn(refresh_a, stdout.getvalue() + stderr.getvalue())
        self.assertNotIn("refresh-B-secret", stdout.getvalue() + stderr.getvalue())

    def test_refresh_rejects_subject_change(self):
        old = jwt_with_subject_and_exp("42", 1100)
        changed_user = jwt_with_subject_and_exp("43", 10000)
        with self.assertRaisesRegex(b1_campaign.TokenRefreshError, "subject"):
            b1_campaign.ensure_fresh_access_token(
                old, "refresh", base_url="https://staging.example.test",
                required_seconds=300, safety_margin_seconds=60,
                refresh_client=lambda *_: (changed_user, "rotated"), now_epoch=1000,
            )

    def test_k6_summary_extracts_rates_success_count_and_success_latency(self):
        summary = {
            "metrics": {
                "checks": {"values": {"rate": 0.999}},
                "sre_successful_requests": {"values": {"count": 58, "rate": 0.966}},
                "sre_successful_request_duration": {"values": {
                    "p(50)": 90.0, "p(95)": 250.0, "p(99)": 420.0, "max": 480.0,
                }},
                "http_req_failed": {"values": {"rate": 0.001}},
                "dropped_iterations": {"values": {"count": 2}},
                "http_reqs": {"values": {"count": 60}},
                "sre_error_requests": {"values": {"count": 2}},
            },
        }
        result = b1_runner.summarize_k6(summary, 0)
        self.assertEqual(0.999, result["checks_rate"])
        self.assertEqual(58, result["successful_requests"])
        self.assertEqual(0.966, result["successful_requests_rate"])
        self.assertEqual({
            "p50_ms": 90.0, "p95_ms": 250.0, "p99_ms": 420.0, "max_ms": 480.0,
        }, result["successful_latency"])
        self.assertEqual(0.001, result["http_req_failed_rate"])
        self.assertEqual(2, result["dropped_iterations"])

    def test_actual_k6_v230_summary_schema_and_absent_zero_counters(self):
        fixture = SCRIPT_DIR / "fixtures" / "k6-v2.3.0-summary.json"
        summary = b1_runner.load_k6_summary(fixture)
        result = b1_runner.summarize_k6(summary, 0)
        self.assertEqual(1.0, result["checks_rate"])
        self.assertEqual(0.0, result["http_req_failed_rate"])
        self.assertEqual(61, result["successful_requests"])
        self.assertAlmostEqual(1.0131181, result["successful_requests_rate"], places=7)
        self.assertEqual({
            "p50_ms": 45.348492,
            "p95_ms": 88.601013,
            "p99_ms": 93.4136344,
            "max_ms": 96.083869,
        }, result["successful_latency"])
        self.assertEqual(0.0, result["dropped_iterations"])
        self.assertEqual(0.0, result["client_failure_count"])
        status, reasons, _ = b1_runner.classify_run(summary, 0, "AVAILABLE")
        self.assertEqual("PASS", status)
        self.assertNotIn("DROPPED_ITERATIONS_METRIC_MISSING", reasons)

        with_drops = {"metrics": dict(summary["metrics"])}
        with_drops["metrics"]["dropped_iterations"] = {"count": 3}
        status, reasons, parsed = b1_runner.classify_run(with_drops, 0, "AVAILABLE")
        self.assertEqual("FAIL", status)
        self.assertEqual(3, parsed["dropped_iterations"])
        self.assertIn("DROPPED_ITERATIONS_NONZERO", reasons)

    def test_unavailable_k6_summary_is_invalid_without_drop_comparison_crash(self):
        status, reasons, parsed = b1_runner.classify_run(
            {"status": "UNAVAILABLE", "reason": "synthetic missing summary"},
            1,
            "AVAILABLE",
        )
        self.assertEqual("INVALID", status)
        self.assertIn("K6_SUMMARY_MISSING_OR_INVALID", reasons)
        self.assertIsNone(parsed["dropped_iterations"])

    def test_missing_k6_summary_still_finalizes_single_run_artifacts(self):
        secret = jwt_with_subject_and_exp("42", 4102444800)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            env_file = root / ".env.b1"
            env_file.write_text("\n".join((
                "BASE_URL=https://staging.example.test",
                f"ACCESS_TOKEN={secret}",
                "SRE_TEST_USER_EMAIL=b1@example.test",
                "SRE_SYSTEM_PROFILE=low-cost",
                "HTTP_TIMEOUT=10s",
                "TOKEN_SAFETY_MARGIN=60s",
            )), encoding="utf-8")
            args = SimpleNamespace(
                env_file=str(env_file), rate="1", duration="60s", run_id="B1-no-summary-r1",
                auth_state_file=str(root / "state" / "b1-auth.json"),
                prometheus_url=None, prometheus_step="15s", allow_without_prometheus=True,
                prometheus_settle_seconds=0, prometheus_before_padding_seconds=30,
                prometheus_after_padding_seconds=30,
            )

            class FakeProcess:
                def poll(self):
                    return 0

            ticks = iter((BASE, BASE + timedelta(seconds=60)))
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                rc = b1_runner.execute_run(
                    args,
                    process_env={"PATH": "/mock/bin", "HOME": str(root)},
                    route_detector=lambda: None,
                    process_runner=lambda *_args, **_kwargs: SimpleNamespace(
                        returncode=1, stdout="", stderr="failed to handle the end-of-test summary",
                    ),
                    popen_factory=lambda *_args, **_kwargs: FakeProcess(),
                    binary_finder=lambda name: f"/mock/{name}",
                    clock=lambda: next(ticks),
                    results_root=root / "results",
                )
            result_dir = root / "results" / "B1-no-summary-r1"
            self.assertEqual(2, rc)
            for filename in ("metadata.json", "prometheus-raw.json", "metrics-summary.json"):
                self.assertTrue((result_dir / filename).is_file(), filename)
            metrics = json.loads((result_dir / "metrics-summary.json").read_text(encoding="utf-8"))
            self.assertEqual("INVALID", metrics["run_status"])
            self.assertIn("K6_SUMMARY_MISSING_OR_INVALID", metrics["stop_reasons"])

    def test_offline_rebuild_uses_saved_k6_and_prometheus_artifacts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            result_dir = Path(temp_dir) / "B1-offline-r1"
            result_dir.mkdir()
            fixture = SCRIPT_DIR / "fixtures" / "k6-v2.3.0-summary.json"
            (result_dir / "k6-summary.json").write_text(fixture.read_text(encoding="utf-8"), encoding="utf-8")
            (result_dir / "metadata.json").write_text(json.dumps({
                "run_id": "B1-offline-r1", "system_profile": "low-cost", "rate": 1,
                "duration": "60s", "start_utc": "2026-09-26T00:00:00+00:00",
                "end_utc": "2026-09-26T00:01:00+00:00", "k6_exit_code": 0,
            }), encoding="utf-8")
            names = b1_runner.CORE_PROMETHEUS_METRICS + ("http_5xx_rps",)
            queries = []
            for name in names:
                points = [] if name == "http_5xx_rps" else [[1000, "1.0"]]
                queries.append({
                    "name": name,
                    "response": {"status": "success", "data": {"result": [
                        {"values": points},
                    ]}},
                })
            (result_dir / "prometheus-raw.json").write_text(json.dumps({
                "workload_start_epoch": 1000, "workload_end_epoch": 1060,
                "queries": queries, "failures": [],
            }), encoding="utf-8")

            rebuilt = b1_runner.rebuild_result_summary(result_dir)
            self.assertEqual("PASS", rebuilt["run_status"])
            self.assertEqual("AVAILABLE", rebuilt["prometheus"]["status"])
            self.assertIsNone(rebuilt["prometheus"]["metrics"]["http_5xx_rps"]["latest"])
            saved = json.loads((result_dir / "metrics-summary.json").read_text(encoding="utf-8"))
            self.assertEqual("PASS", saved["run_status"])
            self.assertEqual(0, saved["k6"]["dropped_iterations"])

    def test_missing_k6_trend_metric_is_null_not_zero(self):
        result = b1_runner.summarize_k6({"metrics": {}}, 0)
        self.assertEqual({
            "p50_ms": None, "p95_ms": None, "p99_ms": None, "max_ms": None,
        }, result["successful_latency"])

    def test_prometheus_url_priority_and_wsl_gateway_resolution(self):
        detector_calls = []

        def detector():
            detector_calls.append(True)
            return "http://172.28.64.1:19090"

        self.assertEqual(
            ("http://prom.example.test", "cli", None),
            b1_runner.resolve_prometheus_url("http://prom.example.test", "http://env.example.test", detector),
        )
        self.assertEqual(
            ("http://env.example.test", "env", None),
            b1_runner.resolve_prometheus_url(None, "http://env.example.test", detector),
        )
        self.assertEqual(
            ("http://172.28.64.1:19090", "wsl-default-gateway", None),
            b1_runner.resolve_prometheus_url(None, None, detector),
        )
        self.assertEqual([True], detector_calls)
        self.assertEqual(
            "http://172.28.64.1:19090",
            b1_runner.detect_windows_host_gateway(
                lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="default via 172.28.64.1 dev eth0\n")
            ),
        )

    def test_prometheus_preflight_requires_success_status(self):
        self.assertEqual(
            {"status": "AVAILABLE", "version": "3.14.0"},
            b1_runner.prometheus_preflight(
                "http://172.28.64.1:19090",
                lambda url: {"status": "success", "data": {"version": "3.14.0"}},
            ),
        )
        with self.assertRaises(b1_runner.RunnerError):
            b1_runner.prometheus_preflight(
                "http://172.28.64.1:19090",
                lambda url: {"status": "error", "errorType": "bad_data"},
            )

    def test_success_with_empty_required_prometheus_series_is_partial_and_invalid(self):
        def empty_success(_url):
            return {"status": "success", "data": {"result": []}}

        result = b1_runner.collect_prometheus(
            "http://prom.example.test", 1000, 1060, fetch_json=empty_success,
        )
        self.assertEqual("PARTIAL", result["summary"]["status"])
        for name in b1_runner.CORE_PROMETHEUS_METRICS:
            self.assertTrue(result["summary"]["metrics"][name]["no_data"])
            self.assertEqual(0, result["summary"]["metrics"][name]["workload_sample_count"])
        status, reasons, _ = b1_runner.classify_run(
            {"metrics": {
                "dropped_iterations": {"values": {"count": 0}},
                "sre_error_requests": {"values": {"count": 0}},
            }},
            0,
            result["summary"]["status"],
        )
        self.assertEqual("INVALID", status)
        self.assertIn("PROMETHEUS_UNAVAILABLE_OR_PARTIAL", reasons)

    def test_empty_5xx_series_is_null_and_does_not_invalidate_core_collection(self):
        start, end = 1000.0, 1060.0

        def core_series(url):
            query = parse_qs(urlsplit(url).query)["query"][0]
            name = next(
                metric_name for metric_name, expression in b1_runner.PROMETHEUS_QUERIES.items()
                if expression == query
            )
            result = [] if name == "http_5xx_rps" else [{
                "metric": {}, "values": [[start + 10, "1.5"], [end - 10, "2.5"]],
            }]
            return {"status": "success", "data": {"result": result}}

        result = b1_runner.collect_prometheus(
            "http://prom.example.test", start, end, fetch_json=core_series,
        )
        self.assertEqual("AVAILABLE", result["summary"]["status"])
        five_xx = result["summary"]["metrics"]["http_5xx_rps"]
        self.assertTrue(five_xx["no_series"])
        self.assertTrue(five_xx["no_data"])
        self.assertEqual(0, five_xx["sample_count"])
        self.assertIsNone(five_xx["average"])
        self.assertIsNone(five_xx["max"])
        self.assertIsNone(five_xx["latest"])

    def test_prometheus_statistics_use_only_workload_samples_not_padding(self):
        start, end = 1000.0, 1100.0
        values = [
            [start - 10, "1000"],
            [start, "2"],
            [start + 50, "4"],
            [end, "6"],
            [end + 10, "900"],
        ]

        result = b1_runner.collect_prometheus(
            "http://prom.example.test",
            start,
            end,
            fetch_json=lambda _url: {"status": "success", "data": {
                "result": [{"metric": {}, "values": values}],
            }},
        )
        chat_rps = result["summary"]["metrics"]["chat_rps"]
        self.assertEqual(5, chat_rps["sample_count"])
        self.assertEqual(3, chat_rps["workload_sample_count"])
        self.assertEqual(4.0, chat_rps["average"])
        self.assertEqual(6.0, chat_rps["max"])
        self.assertEqual(6.0, chat_rps["latest"])
        self.assertEqual({"min": 2.0, "max": 6.0, "average": 4.0, "latest": 6.0}, chat_rps["workload"])

    def test_prometheus_preflight_failure_refuses_load_without_override(self):
        secret = jwt_with_subject_and_exp("42", 4102444800)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            env_file = root / ".env.b1"
            env_file.write_text(
                "\n".join((
                    "BASE_URL=https://staging.example.test",
                    f"ACCESS_TOKEN={secret}",
                    "SRE_TEST_USER_EMAIL=b1@example.test",
                    "SRE_SYSTEM_PROFILE=low-cost",
                )),
                encoding="utf-8",
            )
            args = SimpleNamespace(
                env_file=str(env_file), rate="1", duration="60s", run_id="B1-preflight-refuse",
                auth_state_file=str(root / "state" / "b1-auth.json"),
                prometheus_url=None, prometheus_step="15s", allow_without_prometheus=False,
            )
            with self.assertRaisesRegex(b1_runner.RunnerError, "refusing B1 load"):
                b1_runner.execute_run(
                    args,
                    process_env={"PATH": "/mock/bin"},
                    route_detector=lambda: "http://172.28.64.1:19090",
                    fetch_json=lambda url: {"status": "error"},
                    binary_finder=lambda name: self.fail("binary lookup must follow preflight"),
                    results_root=root / "results",
                )
            self.assertFalse((root / "results").exists())

    def test_synthetic_secret_never_reaches_k6_logs_or_artifacts(self):
        secret = "synthetic.jwt.secret-value"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            summary = root / "k6-summary.json"
            log = root / "k6.log"
            command = b1_runner.build_k6_command("/mock/k6", summary)
            config = {
                "ACCESS_TOKEN": secret,
                "BASE_URL": "https://staging.example.test",
                "RUN_ID": "B1-secret-test",
                "SRE_SYSTEM_PROFILE": "low-cost",
                "RATE": "1",
                "DURATION": "60s",
            }
            child_env = b1_runner.build_k6_environment(
                config,
                {"PATH": "/mock/bin", "ACCESS_TOKEN": "ambient-token", "OTHER_SECRET": "ambient-secret"},
            )
            self.assertNotIn(secret, " ".join(command))
            self.assertEqual(secret, child_env["ACCESS_TOKEN"])
            self.assertNotIn("OTHER_SECRET", child_env)

            def fake_runner(args, **kwargs):
                summary_path = Path(args[args.index("--summary-export") + 1])
                summary_path.write_text(json.dumps({
                    "metrics": {
                        "dropped_iterations": {"values": {"count": 0}},
                        "sre_error_requests": {"values": {"count": 0}},
                        "http_req_failed": {"values": {"rate": 0}},
                        "http_reqs": {"values": {"count": 1}},
                        "sre_successful_requests": {"values": {"count": 1}},
                    },
                    "diagnostic": secret,
                }), encoding="utf-8")
                self.assertEqual(secret, kwargs["env"]["ACCESS_TOKEN"])
                return SimpleNamespace(
                    returncode=0,
                    stdout=f"synthetic output {secret}",
                    stderr=f"Authorization: Bearer {secret}",
                )

            rc, error, exists = b1_runner.run_k6(command, child_env, summary, log, secret, fake_runner)
            self.assertEqual((0, None, True), (rc, error, exists))
            self.assertNotIn(secret, log.read_text(encoding="utf-8"))
            self.assertNotIn("Authorization:", log.read_text(encoding="utf-8"))
            self.assertNotIn(secret, summary.read_text(encoding="utf-8"))
            metadata = root / "metadata.json"
            b1_runner.write_json_artifact(metadata, {"safe": "value", "synthetic": secret}, secret)
            self.assertNotIn(secret, metadata.read_text(encoding="utf-8"))

            exception_log = root / "exception.log"
            def raising_runner(*args, **kwargs):
                raise RuntimeError(secret)

            rc, error, _ = b1_runner.run_k6(
                command, child_env, root / "missing-summary.json", exception_log, secret, raising_runner,
            )
            self.assertEqual(127, rc)
            self.assertNotIn(secret, str(error))
            self.assertNotIn(secret, exception_log.read_text(encoding="utf-8"))

    def test_mocked_single_run_writes_artifacts_without_external_calls(self):
        old_secret = jwt_with_subject_and_exp("42", int(time.time()) + 1)
        secret = jwt_with_subject_and_exp("42", 4102444800)
        old_refresh = "synthetic-refresh-A"
        new_refresh = "synthetic-refresh-B"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            env_file = root / ".env.b1"
            env_file.write_text(
                "\n".join((
                    "BASE_URL=https://staging.example.test",
                    f"ACCESS_TOKEN={old_secret}",
                    "SRE_TEST_USER_EMAIL=b1@example.test",
                    "SRE_SYSTEM_PROFILE=low-cost",
                    "HTTP_TIMEOUT=10s",
                    "TOKEN_SAFETY_MARGIN=60s",
                    f"REFRESH_TOKEN={old_refresh}",
                )),
                encoding="utf-8",
            )
            args = SimpleNamespace(
                env_file=str(env_file), rate="1", duration="60s", run_id="B1-synthetic-001",
                auth_state_file=str(root / "state" / "b1-auth.json"),
                prometheus_url=None, prometheus_step="15s", allow_without_prometheus=False,
                prometheus_settle_seconds=35, prometheus_before_padding_seconds=30,
                prometheus_after_padding_seconds=30,
            )
            args_path = Path(args.auth_state_file)
            query_urls = []
            settle_calls = []
            process_state = {}
            settled = []

            def fake_fetch(url):
                query_urls.append(url)
                if url.endswith("/api/v1/status/buildinfo"):
                    return {"status": "success", "data": {"version": "3.14.0"}}
                self.assertTrue(settled, "Prometheus range collection must follow the settle wait")
                self.assertTrue(process_state["mpstat"].stopped, "mpstat must stop before the settle wait")
                return {
                    "status": "success",
                    "data": {"result": [{
                        "metric": {}, "values": [[BASE.timestamp() + 30, "1.25"]],
                    }]},
                }

            class FakeProcess:
                def __init__(self):
                    self.stopped = False

                def poll(self):
                    return 0 if self.stopped else None

                def terminate(self):
                    self.stopped = True

                def wait(self, timeout=None):
                    return 0

            def fake_popen(*args, **kwargs):
                process_state["mpstat"] = FakeProcess()
                return process_state["mpstat"]

            def fake_sleep(seconds):
                settle_calls.append(seconds)
                self.assertTrue(process_state["mpstat"].stopped)
                settled.append(True)

            def fake_refresh(_base_url, refresh_token):
                self.assertEqual(old_refresh, refresh_token)
                return secret, new_refresh

            def fake_k6(args, **kwargs):
                self.assertEqual(secret, kwargs["env"]["ACCESS_TOKEN"])
                persisted = b1_auth_state.load_auth_state(args_path)
                self.assertEqual((secret, new_refresh), (
                    persisted["access_token"], persisted["refresh_token"],
                ), "rotated state must be persisted before k6 starts")
                self.assertNotIn(secret, " ".join(args))
                output_path = Path(args[args.index("--summary-export") + 1])
                output_path.write_text(json.dumps({
                    "metrics": {
                        "dropped_iterations": {"values": {"count": 0}},
                        "sre_error_requests": {"values": {"count": 0}},
                        "http_req_failed": {"values": {"rate": 0}},
                        "http_reqs": {"values": {"count": 60}},
                        "checks": {"values": {"rate": 1}},
                        "sre_successful_requests": {"values": {"count": 60, "rate": 1}},
                        "sre_successful_request_duration": {"values": {
                            "p(50)": 40, "p(95)": 90, "p(99)": 100, "max": 110,
                        }},
                    },
                }), encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout=f"token={secret}", stderr="")

            ticks = iter((BASE, BASE + timedelta(seconds=60)))
            captured_stdout = StringIO()
            captured_stderr = StringIO()
            with redirect_stdout(captured_stdout), redirect_stderr(captured_stderr):
                rc = b1_runner.execute_run(
                    args,
                    process_env={
                        "PATH": "/mock/bin", "HOME": "/tmp",
                    },
                    route_detector=lambda: "http://172.28.64.1:19090",
                    fetch_json=fake_fetch,
                    process_runner=fake_k6,
                    popen_factory=fake_popen,
                    binary_finder=lambda name: f"/mock/{name}",
                    refresh_client=fake_refresh,
                    clock=lambda: next(ticks),
                    sleep_fn=fake_sleep,
                    results_root=root / "results",
                )
            self.assertEqual(0, rc)
            self.assertNotIn(secret, captured_stdout.getvalue())
            self.assertNotIn(secret, captured_stderr.getvalue())
            result_dir = root / "results" / "B1-synthetic-001"
            expected = {
                "metadata.json", "k6-summary.json", "k6.log", "mpstat.txt",
                "prometheus-raw.json", "metrics-summary.json",
            }
            self.assertEqual(expected, {path.name for path in result_dir.iterdir()})
            self.assertEqual(8, len(query_urls))  # buildinfo preflight + seven query_range calls
            summary = json.loads((result_dir / "metrics-summary.json").read_text(encoding="utf-8"))
            self.assertEqual("PASS", summary["run_status"])
            expected_refresh_metadata = {
                "token_refresh_attempted": True,
                "token_refresh_succeeded": True,
                "token_refresh_count": 1,
            }
            self.assertEqual(expected_refresh_metadata, {
                key: summary[key] for key in expected_refresh_metadata
            })
            metadata = json.loads((result_dir / "metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(expected_refresh_metadata, {
                key: metadata[key] for key in expected_refresh_metadata
            })
            self.assertEqual("ENV_BOOTSTRAP", metadata["auth_source"])
            self.assertTrue(metadata["auth_state_updated"])
            self.assertEqual([35], settle_calls)
            range_urls = [url for url in query_urls if "/api/v1/query_range?" in url]
            self.assertEqual(7, len(range_urls))
            for url in range_urls:
                params = parse_qs(urlsplit(url).query)
                self.assertAlmostEqual(BASE.timestamp() - 30, float(params["start"][0]))
                self.assertAlmostEqual((BASE + timedelta(seconds=90)).timestamp(), float(params["end"][0]))
            raw = json.loads((result_dir / "prometheus-raw.json").read_text(encoding="utf-8"))
            self.assertEqual(BASE.timestamp() - 30, raw["start_epoch"])
            self.assertEqual((BASE + timedelta(seconds=90)).timestamp(), raw["end_epoch"])
            for path in result_dir.iterdir():
                self.assertNotIn(secret, path.read_text(encoding="utf-8", errors="replace"))
                self.assertNotIn(old_secret, path.read_text(encoding="utf-8", errors="replace"))
                self.assertNotIn(old_refresh, path.read_text(encoding="utf-8", errors="replace"))
                self.assertNotIn(new_refresh, path.read_text(encoding="utf-8", errors="replace"))

    def test_campaign_stops_on_nonzero_drop_or_client_failure(self):
        passing = {
            "run_status": "PASS",
            "k6": {"nonzero_exit": False, "dropped_iterations": 0, "client_failure_count": 0},
        }
        self.assertIsNone(b1_campaign.campaign_stop_reason(0, passing))
        dropped = {
            "run_status": "FAIL",
            "stop_reasons": ["DROPPED_ITERATIONS_NONZERO"],
            "k6": {"nonzero_exit": False, "dropped_iterations": 1, "client_failure_count": 0},
        }
        self.assertIsNotNone(b1_campaign.campaign_stop_reason(0, dropped))
        client_failure = {
            "run_status": "FAIL",
            "stop_reasons": ["CLIENT_FAILURE_OBSERVED"],
            "k6": {"nonzero_exit": False, "dropped_iterations": 0, "client_failure_count": 1},
        }
        self.assertIsNotNone(b1_campaign.campaign_stop_reason(0, client_failure))
        self.assertIsNotNone(b1_campaign.campaign_stop_reason(1, passing))

        invalid_prom, reasons, _ = b1_runner.classify_run(
            {
                "metrics": {
                    "dropped_iterations": {"values": {"count": 0}},
                    "sre_error_requests": {"values": {"count": 0}},
                    "http_req_failed": {"values": {"rate": 0}},
                },
            },
            0,
            "UNAVAILABLE",
        )
        self.assertEqual("INVALID", invalid_prom)
        self.assertIn("PROMETHEUS_UNAVAILABLE_OR_PARTIAL", reasons)

    def test_campaign_logs_child_failure_diagnostic_with_secret_redaction(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            access_secret = jwt_with_subject_and_exp("42", 4102444800)
            refresh_secret = "synthetic-refresh-secret"
            env_file = root / ".env.b1"
            write_campaign_env(env_file, access_secret, refresh_secret)
            args = SimpleNamespace(
                env_file=str(env_file), rates="1", duration="60s", cooldown=0,
                run_id_prefix="B1-child-error", prometheus_url=None,
                prometheus_step="15s", allow_without_prometheus=False,
                auth_state_file=str(root / "state" / "b1-auth.json"),
            )

            def failed_child(_command, **_kwargs):
                return SimpleNamespace(
                    returncode=2,
                    stdout=f"child output ACCESS_TOKEN={access_secret} REFRESH_TOKEN={refresh_secret}",
                    stderr="ERROR: unexpected runner failure (TypeError)",
                )

            stderr = StringIO()
            with redirect_stdout(StringIO()), redirect_stderr(stderr):
                rc = b1_campaign.run_campaign(
                    args,
                    process_runner=failed_child,
                    results_root=root / "results",
                    parent_env={"PATH": "/mock/bin"},
                    epoch_clock=lambda: 1000,
                )

            self.assertEqual(1, rc)
            diagnostic = stderr.getvalue()
            self.assertIn("unexpected runner failure (TypeError)", diagnostic)
            self.assertNotIn(access_secret, diagnostic)
            self.assertNotIn(refresh_secret, diagnostic)
            log_path = root / "results" / "B1-child-error-r1" / "runner-child.log"
            self.assertTrue(log_path.is_file())
            log = log_path.read_text(encoding="utf-8")
            self.assertIn("unexpected runner failure (TypeError)", log)
            self.assertNotIn(access_secret, log)
            self.assertNotIn(refresh_secret, log)

    def test_campaign_stops_after_first_failing_rate_without_retry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            env_file = root / ".env.b1"
            env_token = jwt_with_subject_and_exp("42", 4102444800)
            write_campaign_env(env_file, env_token)
            args = SimpleNamespace(
                env_file=str(env_file),
                rates="5,10,20",
                duration="180s",
                cooldown=0,
                run_id_prefix="B1-test-campaign",
                prometheus_url=None,
                prometheus_step="15s",
                allow_without_prometheus=False,
                auth_state_file=str(root / "state" / "b1-auth.json"),
            )
            calls = []

            def fake_runner(command, **kwargs):
                calls.append(command)
                self.assertNotIn("synthetic-secret", " ".join(command))
                self.assertNotIn("ACCESS_TOKEN", kwargs["env"])
                self.assertEqual(env_token, kwargs["env"][b1_campaign.CAMPAIGN_ACCESS_TOKEN_ENV])
                run_id = command[command.index("--run-id") + 1]
                result_dir = root / run_id
                result_dir.mkdir()
                (result_dir / "metrics-summary.json").write_text(json.dumps({
                    "run_status": "FAIL",
                    "stop_reasons": ["DROPPED_ITERATIONS_NONZERO"],
                    "k6": {
                        "nonzero_exit": False,
                        "dropped_iterations": 2,
                        "client_failure_count": 0,
                    },
                }), encoding="utf-8")
                return SimpleNamespace(returncode=1, stdout="ignored", stderr="ignored")

            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                result = b1_campaign.run_campaign(
                    args,
                    process_runner=fake_runner,
                    sleep_fn=lambda seconds: self.fail("no cooldown after failed rate"),
                    results_root=root,
                    parent_env={"PATH": "/mock/bin", "ACCESS_TOKEN": "synthetic-secret"},
                )
            self.assertEqual(1, result)
            self.assertEqual(1, len(calls))
            self.assertEqual("5", calls[0][calls[0].index("--rate") + 1])

    def test_campaign_refreshes_per_run_and_survives_a_simulated_hour(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            access_secret = jwt_with_subject_and_exp("42", 2800)
            refresh_secret = "synthetic-refresh-credential"
            env_file = root / ".env.b1"
            write_campaign_env(env_file, access_secret, refresh_secret)
            args = SimpleNamespace(
                env_file=str(env_file), rates="1,2,3", duration="20m", cooldown=0,
                run_id_prefix="B1-hour-campaign", prometheus_url=None, prometheus_step="15s",
                allow_without_prometheus=False,
                auth_state_file=str(root / "state" / "b1-auth.json"),
            )
            clock = [1000.0]
            runner_tokens = []
            runner_metadata = []
            refresh_inputs = []
            rotated = []
            refresh_stdout = StringIO()
            refresh_stderr = StringIO()

            def fake_refresh(base_url, current_refresh):
                refresh_inputs.append(current_refresh)
                next_index = len(refresh_inputs)
                new_access = jwt_with_subject_and_exp("42", int(clock[0] + 1800))
                new_refresh = f"rotated-refresh-{next_index}"
                rotated.append((new_access, new_refresh))
                return new_access, new_refresh

            def fake_runner(command, **kwargs):
                run_id = command[command.index("--run-id") + 1]
                self.assertNotIn("REFRESH_TOKEN", kwargs["env"])
                runner_tokens.append(kwargs["env"][b1_campaign.CAMPAIGN_ACCESS_TOKEN_ENV])
                runner_metadata.append({key: kwargs["env"][key] for key in (
                    "SRE_TOKEN_REFRESH_ATTEMPTED", "SRE_TOKEN_REFRESH_SUCCEEDED", "SRE_TOKEN_REFRESH_COUNT",
                )})
                self.assertNotIn(runner_tokens[-1], " ".join(command))
                result_dir = root / run_id
                result_dir.mkdir()
                (result_dir / "metrics-summary.json").write_text(json.dumps({
                    "run_status": "PASS",
                    "stop_reasons": [],
                    "k6": {"nonzero_exit": False, "dropped_iterations": 0, "client_failure_count": 0},
                }), encoding="utf-8")
                clock[0] += 1200
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with redirect_stdout(refresh_stdout), redirect_stderr(refresh_stderr):
                result = b1_campaign.run_campaign(
                    args, process_runner=fake_runner, refresh_client=fake_refresh,
                    epoch_clock=lambda: clock[0], sleep_fn=lambda _: None,
                    results_root=root, parent_env={"PATH": "/mock/bin", "ACCESS_TOKEN": "ambient-stale"},
                )

            self.assertEqual(0, result)
            self.assertEqual(3600, clock[0] - 1000)
            self.assertEqual([refresh_secret, "rotated-refresh-1"], refresh_inputs)
            self.assertEqual([access_secret, rotated[0][0], rotated[1][0]], runner_tokens)
            self.assertEqual([
                {"SRE_TOKEN_REFRESH_ATTEMPTED": "false", "SRE_TOKEN_REFRESH_SUCCEEDED": "false", "SRE_TOKEN_REFRESH_COUNT": "0"},
                {"SRE_TOKEN_REFRESH_ATTEMPTED": "true", "SRE_TOKEN_REFRESH_SUCCEEDED": "true", "SRE_TOKEN_REFRESH_COUNT": "1"},
                {"SRE_TOKEN_REFRESH_ATTEMPTED": "true", "SRE_TOKEN_REFRESH_SUCCEEDED": "true", "SRE_TOKEN_REFRESH_COUNT": "2"},
            ], runner_metadata)
            all_secrets = [access_secret, refresh_secret]
            all_secrets.extend(token for pair in rotated for token in pair)
            self.assertTrue(all(token not in refresh_stdout.getvalue() for token in all_secrets))
            self.assertTrue(all(token not in refresh_stderr.getvalue() for token in all_secrets))
            for result_file in root.glob("B1-hour-campaign-r*/**/*"):
                if result_file.is_file():
                    contents = result_file.read_text(encoding="utf-8")
                    self.assertTrue(all(token not in contents for token in all_secrets))

    def test_refresh_failure_stops_campaign_and_writes_invalid_artifact(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            access_secret = jwt_with_subject_and_exp("42", 1100)
            refresh_secret = "synthetic-refresh-failure-secret"
            env_file = root / ".env.b1"
            write_campaign_env(env_file, access_secret, refresh_secret)
            args = SimpleNamespace(
                env_file=str(env_file), rates="1,2", duration="60s", cooldown=0,
                run_id_prefix="B1-refresh-failure", prometheus_url=None, prometheus_step="15s",
                allow_without_prometheus=False,
                auth_state_file=str(root / "state" / "b1-auth.json"),
            )
            launched = []
            stdout = StringIO()
            stderr = StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                result = b1_campaign.run_campaign(
                    args,
                    process_runner=lambda *args, **kwargs: launched.append(True),
                    refresh_client=lambda *_: (_ for _ in ()).throw(RuntimeError(access_secret + refresh_secret)),
                    epoch_clock=lambda: 1000,
                    results_root=root,
                    parent_env={"PATH": "/mock/bin"},
                )
            self.assertEqual(2, result)
            self.assertEqual([], launched)
            self.assertIn("TOKEN_REFRESH_FAILED", stderr.getvalue())
            self.assertNotIn(access_secret, stdout.getvalue() + stderr.getvalue())
            self.assertNotIn(refresh_secret, stdout.getvalue() + stderr.getvalue())
            result_dir = root / "B1-refresh-failure-r1"
            summary = json.loads((result_dir / "metrics-summary.json").read_text(encoding="utf-8"))
            self.assertEqual("INVALID", summary["run_status"])
            self.assertEqual(["TOKEN_REFRESH_FAILED"], summary["stop_reasons"])
            self.assertTrue(summary["token_refresh_attempted"])
            self.assertFalse(summary["token_refresh_succeeded"])
            self.assertEqual(1, summary["token_refresh_count"])
            for path in result_dir.iterdir():
                contents = path.read_text(encoding="utf-8")
                self.assertNotIn(access_secret, contents)
                self.assertNotIn(refresh_secret, contents)


class WriterTests(unittest.TestCase):
    def test_markers_are_unique_and_within_chat_title_limit(self):
        markers = [writer.build_marker("a7f3", sequence) for sequence in range(1, 101)]
        self.assertEqual(len(markers), len(set(markers)))
        self.assertTrue(all(len(marker) <= 50 for marker in markers))
        self.assertEqual("[SW:a7f3:000001]", markers[0])

    def test_default_worker_pool_has_two_times_the_minimum_margin(self):
        self.assertEqual(10, writer.minimum_in_flight(2, 5))
        self.assertEqual(20, writer.default_worker_count(2, 5))

    def test_http_exception_always_becomes_a_safe_client_exception_row(self):
        class BrokenOpener:
            def open(self, request, timeout):
                raise http.client.HTTPException("synthetic secret-like detail")

        class Api:
            base_url = "https://staging.example.test"
            access_token = "synthetic-token"
            opener = BrokenOpener()

        chat_writer = writer.ChatWriter(Api(), "a7f3", "low-cost", "control", 2, 1, 1)
        result = chat_writer.request(1, BASE)
        self.assertEqual("CLIENT_EXCEPTION", result["error_classification"])
        self.assertEqual("HTTPException", result["client_exception_type"])
        self.assertEqual("a7f3:000001", result["request_id"])
        self.assertEqual("[SW:a7f3:000001]", result["marker"])
        self.assertTrue(result["actual_send_ts"])
        self.assertTrue(result["completion_ts"])
        self.assertNotIn("synthetic secret-like detail", str(result))

    def test_timeout_while_reading_body_precedes_201_status(self):
        class FakeHeaders(dict):
            pass

        class TimedOutResponse:
            headers = FakeHeaders({"Date": "Fri, 25 Sep 2026 12:00:00 GMT"})

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def getcode(self):
                return 201

            def read(self):
                raise socket.timeout()

        class SlowOpener:
            def open(self, request, timeout):
                return TimedOutResponse()

        class Api:
            base_url = "https://staging.example.test"
            access_token = "synthetic-token"
            opener = SlowOpener()

        chat_writer = writer.ChatWriter(Api(), "a7f3", "low-cost", "control", 2, 1, 1)
        result = chat_writer.request(1, BASE)
        self.assertEqual(201, result["http_status"])
        self.assertEqual("TIMEOUT", result["error_classification"])

    def test_open_loop_keeps_slots_independent_and_records_delay(self):
        first_started = threading.Event()
        second_started = threading.Event()
        third_started = threading.Event()
        release_first = threading.Event()
        state_lock = threading.Lock()
        active = 0
        max_active = 0
        result = []
        runner_error = []

        def fake_request(sequence, intended):
            nonlocal active, max_active
            actual = datetime.now(timezone.utc)
            with state_lock:
                active += 1
                max_active = max(max_active, active)
            if sequence == 1:
                first_started.set()
                release_first.wait(2)
            elif sequence == 2:
                second_started.set()
            elif sequence == 3:
                third_started.set()
            try:
                return {
                    "request_id": f"{sequence:06d}",
                    "intended_send_ts": intended,
                    "actual_send_ts": actual,
                    "scheduling_delay_ms": round((actual - intended).total_seconds() * 1000, 3),
                }
            finally:
                with state_lock:
                    active -= 1

        def dispatch():
            try:
                result.extend(writer.run_open_loop(10, 0.3, fake_request, max_in_flight=2))
            except Exception as error:  # surfaced in the test thread
                runner_error.append(error)

        thread = threading.Thread(target=dispatch)
        thread.start()
        try:
            self.assertTrue(first_started.wait(1))
            self.assertTrue(second_started.wait(1))
            self.assertTrue(third_started.wait(1))
            self.assertTrue(thread.is_alive(), "first delayed request should still be in flight")
        finally:
            release_first.set()
            thread.join(2)

        self.assertFalse(thread.is_alive())
        self.assertEqual([], runner_error)
        self.assertEqual(2, max_active)
        self.assertEqual(3, len(result))
        self.assertAlmostEqual(0.1, (result[1]["intended_send_ts"] - result[0]["intended_send_ts"]).total_seconds())
        self.assertTrue(all("scheduling_delay_ms" in row for row in result))


def point(metric, run_start, offset, value=1, scenario="normal_before", phase="load"):
    return {
        "metric": metric,
        "time": run_start + timedelta(seconds=offset),
        "value": value,
        "scenario": scenario,
        "phase": phase,
    }


def passing_window_points(run_start, start, scenario="normal_after", count=10):
    points = []
    for second in range(start, start + count):
        points.extend([
            point("http_reqs", run_start, second, scenario=scenario),
            point("sre_successful_requests", run_start, second, scenario=scenario),
            point("sre_successful_request_duration", run_start, second, 100, scenario),
        ])
    return points


def failing_window_points(run_start, start, scenario="overload"):
    points = []
    for second in range(start, start + 10):
        points.append(point("http_reqs", run_start, second, scenario=scenario))
        if second % 5 == 0:
            points.extend([
                point("sre_successful_requests", run_start, second, scenario=scenario),
                point("sre_successful_request_duration", run_start, second, 700, scenario),
            ])
        else:
            points.append(point("sre_error_requests", run_start, second, scenario=scenario))
            points.append(point("sre_timeout_errors", run_start, second, scenario=scenario))
    return points


class RecoveryAnalyzerTests(unittest.TestCase):
    def test_json_loader_filters_setup_samples_and_reads_anchor(self):
        records = [
            {"type": "Point", "metric": "sre_run_anchor", "data": {
                "time": (BASE + timedelta(seconds=100)).isoformat(), "value": 1, "tags": {"phase": "anchor"},
            }},
            {"type": "Point", "metric": "http_reqs", "data": {
                "time": (BASE + timedelta(seconds=99)).isoformat(), "value": 1, "tags": {"phase": "setup"},
            }},
            {"type": "Point", "metric": "http_reqs", "data": {
                "time": (BASE + timedelta(seconds=121)).isoformat(), "value": 1,
                "tags": {"phase": "load", "scenario": "overload"},
            }},
            {"type": "Metric", "metric": "http_reqs", "data": {"type": "counter"}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            raw = Path(directory) / "raw.json"
            raw.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
            points = recovery.load_k6_points(raw)
        anchor, source = recovery.run_anchor(points)
        self.assertEqual(BASE + timedelta(seconds=100), anchor)
        self.assertEqual("sre_run_anchor", source)
        self.assertEqual({"sre_run_anchor", "http_reqs"}, {item["metric"] for item in points})
        self.assertEqual(2, len(points))

    def test_missing_anchor_requires_explicit_legacy_fallback(self):
        points = [point("http_reqs", BASE, 1)]
        with self.assertRaisesRegex(ValueError, "no sre_run_anchor"):
            recovery.run_anchor(points)
        legacy, source = recovery.run_anchor(points, allow_legacy=True, legacy_run_start=BASE.isoformat())
        self.assertEqual(BASE, legacy)
        self.assertEqual("explicit_legacy_run_start", source)

    def test_anchor_offset_completion_windows_and_delayed_overload_completion(self):
        anchor = BASE + timedelta(seconds=100)
        points = []
        for window_start in (0, 10, 20, 30, 40, 50):
            points.extend(passing_window_points(anchor, window_start, "normal_before"))
        for window_start in (65, 75, 85, 95, 105, 115):
            points.extend(failing_window_points(anchor, window_start, "overload"))
        # A request originated during overload but completed in normal_after.
        points.extend([
            point("http_reqs", anchor, 126, scenario="overload"),
            point("sre_error_requests", anchor, 126, scenario="overload"),
            point("sre_timeout_errors", anchor, 126, scenario="overload"),
        ])
        points.extend(passing_window_points(anchor, 127, "normal_after", count=8))
        for window_start in (135, 145, 155, 165, 175):
            points.extend(passing_window_points(anchor, window_start, "normal_after"))
        result = recovery.analyze_points(
            points, run_start=anchor, low_rate=1, low_seconds=65, high_seconds=60,
            recovery_seconds=60, window_seconds=10,
        )
        first_recovery = result["windows"][0]
        self.assertIn("overload", first_recovery["origin_scenarios"])
        self.assertFalse(first_recovery["meets_user_slo"])
        self.assertEqual(anchor.isoformat(), result["run_start_utc"])
        self.assertEqual((anchor + timedelta(seconds=125)).isoformat(), result["recovery_start_utc"])
        self.assertEqual("RECOVERED", result["recovery"]["state"])
        self.assertEqual(40, result["recovery"]["recovery_time_seconds"])

    def test_drop_in_every_recovery_window_prevents_recovery(self):
        points = []
        for start in (20, 30, 40):
            points.extend(passing_window_points(BASE, start))
            points.append(point("dropped_iterations", BASE, start + 1, scenario="normal_after", phase=None))
        result = recovery.analyze_points(
            points, run_start=BASE, low_rate=1, low_seconds=10, high_seconds=10,
            recovery_seconds=30, window_seconds=10,
        )
        self.assertTrue(all(window["dropped_iterations"] == 1 for window in result["windows"]))
        self.assertEqual("NOT_RECOVERED", result["recovery"]["state"])

    def test_low_rate_expected_200_but_one_completion_is_not_recovered(self):
        points = []
        for start in (20, 30, 40):
            points.extend([
                point("http_reqs", BASE, start + 1),
                point("sre_successful_requests", BASE, start + 1),
                point("sre_successful_request_duration", BASE, start + 1, 50),
            ])
        result = recovery.analyze_points(
            points, run_start=BASE, low_rate=20, low_seconds=10, high_seconds=10,
            recovery_seconds=30, window_seconds=10,
        )
        self.assertEqual(1, result["windows"][0]["completed_count"])
        self.assertEqual(180, result["windows"][0]["minimum_completed_count"])
        self.assertFalse(result["windows"][0]["enough_throughput"])
        self.assertEqual("NOT_RECOVERED", result["recovery"]["state"])

    def test_ninety_percent_completion_boundary_passes(self):
        points = []
        for start in (20, 30, 40):
            for request in range(18):
                at = start + request / 2
                points.extend([
                    point("http_reqs", BASE, at),
                    point("sre_successful_requests", BASE, at),
                    point("sre_successful_request_duration", BASE, at, 100),
                ])
        result = recovery.analyze_points(
            points, run_start=BASE, low_rate=2, low_seconds=10, high_seconds=10,
            recovery_seconds=30, window_seconds=10,
        )
        self.assertEqual(18, result["windows"][0]["completed_count"])
        self.assertTrue(result["windows"][0]["meets_user_slo"])
        self.assertEqual("RECOVERED", result["recovery"]["state"])

    def test_partial_final_window_is_excluded_and_high_drop_is_observational(self):
        points = []
        points.append(point("dropped_iterations", BASE, 15, scenario="overload", phase=None))
        points.append(point("dropped_iterations", BASE, 22, scenario="normal_after", phase=None))
        points.extend(passing_window_points(BASE, 20))
        points.extend(passing_window_points(BASE, 30))
        points.extend(passing_window_points(BASE, 40, count=5))
        result = recovery.analyze_points(
            points, run_start=BASE, low_rate=1, low_seconds=10, high_seconds=10,
            recovery_seconds=25, window_seconds=10,
        )
        self.assertEqual(2, len(result["windows"]))
        self.assertTrue(result["partial_final_window_excluded"])
        self.assertEqual(1, result["dropped_iterations_by_origin_scenario"]["overload"])
        self.assertEqual(1, result["dropped_iterations_by_origin_scenario"]["normal_after"])
        self.assertEqual("NOT_RECOVERED", result["recovery"]["state"])

    def test_recovery_not_reached_when_slo_windows_fail(self):
        points = []
        for start in (20, 30, 40):
            points.extend(failing_window_points(BASE, start, "normal_after"))
        result = recovery.analyze_points(
            points, run_start=BASE, low_rate=1, low_seconds=10, high_seconds=10,
            recovery_seconds=30, window_seconds=10,
        )
        self.assertEqual("NOT_RECOVERED", result["recovery"]["state"])


class ReconciliationTests(unittest.TestCase):
    run_id = "a7f3"

    def request(self, sequence, status=201, *, error=None, response_id=None, response_title=None,
                mode="control", profile="low-cost", planned=1, rate=1.0,
                actual_send=None, completion=None, delay=0.0, latency=100.0):
        marker = writer.build_marker(self.run_id, sequence)
        actual_send = actual_send or BASE + timedelta(seconds=sequence - 1)
        completion = completion or actual_send + timedelta(milliseconds=100)
        if error is None:
            error = "HTTP_2XX" if 200 <= status < 300 else ""
        if response_id is None and 200 <= status < 300:
            response_id = sequence
        return {
            "run_id": self.run_id,
            "system_profile": profile,
            "mode": mode,
            "planned_request_count": planned,
            "write_rate": rate,
            "request_id": f"{self.run_id}:{sequence:06d}",
            "marker": marker if response_title is None else response_title if response_title.startswith("[SW:") else marker,
            "intended_send_ts": actual_send.isoformat(),
            "actual_send_ts": actual_send.isoformat(),
            "completion_ts": completion.isoformat(),
            "scheduling_delay_ms": delay,
            "http_status": status,
            "latency_ms": latency,
            "response_chat_id": response_id if response_id is not None else "",
            "response_chat_title": marker if response_title is None else response_title,
            "response_date_header": "Fri, 25 Sep 2026 12:00:00 GMT",
            "error_classification": error,
            "client_exception_type": "",
        }

    def chat(self, sequence, chat_id=None, title=None):
        return {
            "chatId": sequence if chat_id is None else chat_id,
            "chatTitle": writer.build_marker(self.run_id, sequence) if title is None else title,
        }

    def artifact(self, rows, chats, *, mode="control", profile="low-cost", captured_delta=61):
        last_completion = max(reconciler.parse_timestamp(row["completion_ts"], "completion_ts") for row in rows)
        return {
            "schema_version": 1,
            "run_id": self.run_id,
            "system_profile": profile,
            "mode": mode,
            "captured_at_utc": (last_completion + timedelta(seconds=captured_delta)).isoformat(),
            "readback_source": "authenticated GET /api/v1/chats (active Chat application read path)",
            "chats": chats,
        }

    def reconcile(self, rows, chats, *, mode="control", profile="low-cost", captured_delta=61,
                  promote=None, control_p99=100):
        artifact = self.artifact(rows, chats, mode=mode, profile=profile, captured_delta=captured_delta)
        return reconciler.reconcile(
            rows, artifact, self.run_id, promote_utc=promote, control_p99_ms=control_p99,
        )

    def test_transport_error_precedes_201_status(self):
        request = self.request(1, 201, error="TIMEOUT", mode="switchover")
        result = self.reconcile([request], [self.chat(1)], mode="switchover", promote=BASE.isoformat())
        self.assertEqual("DEGRADED", result["verdict"])
        self.assertEqual(1, result["counts"]["AMBIGUOUS_COMMITTED"])
        self.assertEqual("AMBIGUOUS_COMMITTED", result["request_classifications"][0]["classification"])

    def test_switch_availability_anomalies_are_degraded(self):
        ambiguous = self.request(1, 0, error="TIMEOUT", mode="switchover")
        result = self.reconcile([ambiguous], [self.chat(1)], mode="switchover", promote=BASE.isoformat())
        self.assertEqual("DEGRADED", result["verdict"])
        committed_5xx = self.request(1, 503, error="HTTP_5XX", mode="switchover")
        result = self.reconcile([committed_5xx], [self.chat(1)], mode="switchover", promote=BASE.isoformat())
        self.assertEqual("DEGRADED", result["verdict"])
        failed = self.request(1, 0, error="TIMEOUT", mode="switchover")
        result = self.reconcile([failed], [], mode="switchover", promote=BASE.isoformat())
        self.assertEqual("DEGRADED", result["verdict"])
        self.assertEqual(1, result["counts"]["FAILED"])

    def test_control_anomaly_is_a_control_gate_failure(self):
        row = self.request(1, 0, error="TIMEOUT")
        result = self.reconcile([row], [self.chat(1)])
        self.assertEqual("CONTROL_GATE_FAIL", result["verdict"])
        self.assertEqual("CONTROL_GATE_FAIL", result["control_gate"]["state"])
        self.assertTrue(result["control_gate_reasons"])

    def test_correctness_loss_is_a_fourth_verdict(self):
        row = self.request(1, 201, mode="switchover")
        result = self.reconcile([row], [], mode="switchover", promote=BASE.isoformat())
        self.assertEqual("CORRECTNESS_FAIL", result["verdict"])
        self.assertEqual(1, result["counts"]["ACKNOWLEDGED_WRITE_LOSS"])

    def test_duplicate_and_response_mismatch_are_correctness_failures(self):
        row = self.request(1, 201, mode="switchover")
        result = self.reconcile([row], [self.chat(1), self.chat(1, chat_id=11)], mode="switchover", promote=BASE.isoformat())
        self.assertEqual("CORRECTNESS_FAIL", result["verdict"])
        self.assertEqual(1, result["counts"]["DUPLICATE"])
        mismatch = self.request(1, 201, response_title="wrong title", mode="switchover")
        result = self.reconcile([mismatch], [self.chat(1)], mode="switchover", promote=BASE.isoformat())
        self.assertEqual("CORRECTNESS_FAIL", result["verdict"])
        self.assertEqual(1, result["counts"]["RESPONSE_MISMATCH"])
        changed_readback = self.request(1, 201, mode="switchover")
        result = self.reconcile(
            [changed_readback], [self.chat(1, title="changed title")],
            mode="switchover", promote=BASE.isoformat(),
        )
        self.assertEqual("CORRECTNESS_FAIL", result["verdict"])
        self.assertEqual(1, result["counts"]["RESPONSE_MISMATCH"])

    def test_normal_control_is_pass(self):
        row = self.request(1, 201)
        result = self.reconcile([row], [self.chat(1)])
        self.assertEqual("PASS", result["verdict"])
        self.assertEqual("CONTROL_GATE_PASS", result["control_gate"]["state"])

    def test_orphan_is_invalid(self):
        row = self.request(1, 201)
        result = self.reconcile([row], [self.chat(2)])
        self.assertEqual("INVALID", result["verdict"])
        self.assertEqual(1, result["counts"]["ORPHAN_ROW"])

    def test_request_sequence_missing_and_duplicate_are_invalid(self):
        missing = self.request(1, 201, planned=2)
        result = self.reconcile([missing], [self.chat(1)])
        self.assertEqual("INVALID", result["verdict"])
        self.assertIn("REQUEST_SEQUENCE_MISSING_OR_OUT_OF_RANGE", result["invalid_reasons"])
        duplicate = self.request(1, 201, planned=1)
        result = self.reconcile([duplicate, dict(duplicate)], [self.chat(1)])
        self.assertEqual("INVALID", result["verdict"])
        self.assertIn("REQUEST_SEQUENCE_DUPLICATE", result["invalid_reasons"])

    def test_mixed_profile_wrong_mode_and_early_snapshot_are_invalid(self):
        first = self.request(1, 201, planned=2)
        second = self.request(2, 201, planned=2, profile="ha")
        result = self.reconcile([first, second], [self.chat(1), self.chat(2)])
        self.assertEqual("INVALID", result["verdict"])
        self.assertIn("WRITER_PROFILE_MISSING_OR_MIXED", result["invalid_reasons"])
        row = self.request(1, 201)
        result = self.reconcile([row], [self.chat(1)], mode="switchover")
        self.assertEqual("INVALID", result["verdict"])
        self.assertIn("READBACK_MODE_MISMATCH", result["invalid_reasons"])
        wrong_run_artifact = self.artifact([row], [self.chat(1)])
        wrong_run_artifact["run_id"] = "b8c4"
        wrong_run = reconciler.reconcile([row], wrong_run_artifact, self.run_id)
        self.assertEqual("INVALID", wrong_run["verdict"])
        self.assertIn("READBACK_RUN_ID_MISMATCH", wrong_run["invalid_reasons"])
        result = self.reconcile([row], [self.chat(1)], captured_delta=59.9)
        self.assertEqual("INVALID", result["verdict"])
        self.assertIn("READBACK_SETTLING_TIME_INSUFFICIENT", result["invalid_reasons"])

    def test_auth_other_4xx_and_client_exception_are_invalid(self):
        for status, error, expected in (
            (401, "AUTH_INVALID", "AUTH_INVALID"),
            (409, "OTHER_4XX", "OTHER_4XX"),
            (201, "CLIENT_EXCEPTION", "CLIENT_EXCEPTION"),
        ):
            with self.subTest(expected=expected):
                row = self.request(1, status, error=error)
                result = self.reconcile([row], [self.chat(1)])
                self.assertEqual("INVALID", result["verdict"])
                self.assertEqual(1, result["counts"][expected])

    def test_control_scheduling_delay_threshold_is_enforced(self):
        row = self.request(1, 201, delay=1001)
        result = self.reconcile([row], [self.chat(1)])
        self.assertEqual("CONTROL_GATE_FAIL", result["verdict"])
        self.assertIn("CONTROL_SCHEDULING_DELAY_EXCEEDED", result["control_gate_reasons"])

    def test_disruption_at_promote_plus_15_recovers_after_onset(self):
        rows = [
            self.request(seq, 201, mode="switchover", planned=26)
            for seq in range(1, 16)
        ]
        rows.append(self.request(16, 0, error="TIMEOUT", mode="switchover", planned=26))
        rows.extend(
            self.request(seq, 201, mode="switchover", planned=26)
            for seq in range(17, 27)
        )
        result = self.reconcile(
            rows, [self.chat(seq) for seq in range(1, 16)] + [self.chat(seq) for seq in range(17, 27)],
            mode="switchover", promote=BASE.isoformat(),
        )
        self.assertEqual("RECOVERED", result["recovery"]["state"])
        self.assertEqual((BASE + timedelta(seconds=15)).isoformat(), result["recovery"]["onset_utc"])
        self.assertEqual((BASE + timedelta(seconds=16)).isoformat(), result["recovery"]["t_recover_utc"])
        self.assertGreater(
            reconciler.parse_timestamp(result["recovery"]["t_recover_utc"], "t_recover"),
            reconciler.parse_timestamp(result["recovery"]["onset_utc"], "onset"),
        )

    def test_no_disruption_is_not_reported_as_zero_second_recovery(self):
        rows = [self.request(seq, 201, mode="switchover", planned=10) for seq in range(1, 11)]
        result = self.reconcile(
            rows, [self.chat(seq) for seq in range(1, 11)], mode="switchover", promote=BASE.isoformat(),
        )
        self.assertEqual("NO_DISRUPTION_OBSERVED", result["recovery"]["state"])
        self.assertIsNone(result["recovery"]["t_recover_utc"])
        self.assertIsNone(result["recovery"]["error_window"])

    def test_latency_only_disruption_recovers_after_stable_requests(self):
        rows = [
            self.request(
                seq, 201, mode="switchover", planned=13,
                latency=1500.0 if seq <= 3 else 100.0,
            )
            for seq in range(1, 14)
        ]
        result = self.reconcile(
            rows, [self.chat(seq) for seq in range(1, 14)],
            mode="switchover", promote=BASE.isoformat(), control_p99=100,
        )
        self.assertEqual("RECOVERED", result["recovery"]["state"])
        self.assertEqual(BASE.isoformat(), result["recovery"]["onset_utc"])
        self.assertEqual((BASE + timedelta(seconds=3)).isoformat(), result["recovery"]["t_recover_utc"])
        self.assertIsNone(result["recovery"]["error_window"])
        self.assertEqual({
            "start_utc": BASE.isoformat(),
            "end_utc": (BASE + timedelta(seconds=2)).isoformat(),
            "disruption_count": 3,
        }, result["recovery"]["disruption_window"])

    def test_slow_success_after_recovery_is_not_a_relapse(self):
        rows = [self.request(1, 0, error="TIMEOUT", mode="switchover", planned=12)]
        rows.extend(
            self.request(seq, 201, mode="switchover", planned=12)
            for seq in range(2, 12)
        )
        rows.append(self.request(12, 201, mode="switchover", planned=12, latency=1500.0))
        result = self.reconcile(
            rows, [self.chat(seq) for seq in range(2, 13)],
            mode="switchover", promote=BASE.isoformat(),
        )
        self.assertEqual("RECOVERED", result["recovery"]["state"])
        self.assertEqual(1, result["recovery"]["slow_request_count"])

    def test_non_normal_classification_after_stable_group_is_relapse(self):
        rows = [self.request(1, 0, error="TIMEOUT", mode="switchover", planned=12)]
        rows.extend(
            self.request(seq, 201, mode="switchover", planned=12)
            for seq in range(2, 12)
        )
        rows.append(self.request(12, 0, error="TIMEOUT", mode="switchover", planned=12))
        result = self.reconcile(
            rows, [self.chat(seq) for seq in range(2, 12)],
            mode="switchover", promote=BASE.isoformat(),
        )
        self.assertEqual("RELAPSE", result["recovery"]["state"])

    def test_pre_promote_send_is_excluded_even_if_completion_is_later(self):
        rows = []
        for seq in range(1, 11):
            send = BASE + timedelta(seconds=seq - 1)
            completion = send + timedelta(seconds=10) if seq == 1 else send + timedelta(milliseconds=100)
            rows.append(self.request(
                seq, 201, mode="switchover", planned=10, actual_send=send, completion=completion,
            ))
        result = self.reconcile(
            rows, [self.chat(seq) for seq in range(1, 11)], mode="switchover",
            promote=(BASE + timedelta(seconds=1)).isoformat(),
        )
        self.assertEqual("NO_DISRUPTION_OBSERVED", result["recovery"]["state"])
        self.assertEqual(9, result["recovery"]["eligible_post_promote_request_count"])

    def test_first_success_then_failure_does_not_recover(self):
        rows = [self.request(seq, 201, mode="switchover", planned=10) for seq in range(1, 10)]
        rows.append(self.request(10, 0, error="TIMEOUT", mode="switchover", planned=10))
        result = self.reconcile(
            rows, [self.chat(seq) for seq in range(1, 10)], mode="switchover", promote=BASE.isoformat(),
        )
        self.assertEqual("NOT_REACHED", result["recovery"]["state"])


if __name__ == "__main__":
    unittest.main()
