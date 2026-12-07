#!/usr/bin/env python3
"""Offline tests for configure-gitlab-resource-group.py using a mocked API."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import tempfile
from pathlib import Path
import sys


SCRIPT = Path(__file__).with_name("configure-gitlab-resource-group.py")
TOKEN_MARKER = "G5_2_TOKEN_DO_NOT_PRINT_7319"


spec = importlib.util.spec_from_file_location("resource_group_configure", SCRIPT)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def assert_no_marker(stdout, stderr):
    combined = stdout + stderr
    if TOKEN_MARKER in combined:
        raise AssertionError("API token marker leaked to script output.")


def base_env(policy_path):
    env = os.environ.copy()
    env.update(
        {
            "RUNTIME_RESOURCE_GROUP_POLICY_FILE": str(policy_path),
            "CI_API_V4_URL": "https://gitlab.example.invalid/api/v4",
            "CI_PROJECT_ID": "group/project",
            "GITLAB_RESOURCE_GROUP_TOKEN": TOKEN_MARKER,
        }
    )
    return env


def run(env, mode="unordered", scenario="normal"):
    calls = []
    state = {"mode": mode}

    def fake_api_request(method, url, token, form=None):
        calls.append((method, url, token, form))
        if scenario == "missing" and method == "GET":
            return 404, None
        if scenario == "get-failure" and method == "GET":
            return 500, None
        if method == "PUT":
            if scenario != "stale-after-put":
                state["mode"] = form["process_mode"]
            return 200, {"key": "runtime-deploy", "process_mode": state["mode"]}
        return 200, {"key": "runtime-deploy", "process_mode": state["mode"]}

    module.api_request = fake_api_request
    old_environment = os.environ.copy()
    os.environ.clear()
    os.environ.update(env)
    stdout = io.StringIO()
    stderr = io.StringIO()
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                module.main()
                return 0, stdout.getvalue(), stderr.getvalue(), calls
            except SystemExit as exc:
                return int(exc.code), stdout.getvalue(), stderr.getvalue(), calls
    finally:
        os.environ.clear()
        os.environ.update(old_environment)


def main():
    with tempfile.TemporaryDirectory(prefix="g5-2-resource-group-test-") as temp_dir:
        policy = Path(temp_dir) / "policy.env"
        policy.write_text(
            "RUNTIME_RESOURCE_GROUP_KEY=runtime-deploy\n"
            "RUNTIME_RESOURCE_GROUP_PROCESS_MODE=oldest_first\n",
            encoding="utf-8",
        )
        # A: unordered is updated and then verified.
        code, stdout, stderr, calls = run(base_env(policy))
        assert code == 0, stderr
        assert [call[0] for call in calls] == ["GET", "PUT", "GET"]
        assert calls[1][3] == {"process_mode": "oldest_first"}
        assert "/projects/group%2Fproject/resource_groups/runtime-deploy" in calls[0][1]
        assert_no_marker(stdout, stderr)

        # B: already desired is idempotent and does not PUT.
        code, stdout, stderr, calls = run(base_env(policy), mode="oldest_first")
        assert code == 0, stderr
        assert [call[0] for call in calls] == ["GET", "GET"]
        assert_no_marker(stdout, stderr)

        # C: an update that does not stick fails closed.
        code, stdout, stderr, calls = run(base_env(policy), scenario="stale-after-put")
        assert code != 0
        assert_no_marker(stdout, stderr)

        # D: GET failure fails closed.
        code, stdout, stderr, calls = run(base_env(policy), scenario="get-failure")
        assert code != 0
        assert_no_marker(stdout, stderr)

        # Resource group absence is an explicit operator error, never a fallback.
        code, stdout, stderr, calls = run(base_env(policy), scenario="missing")
        assert code != 0
        assert "does not exist" in stderr
        assert_no_marker(stdout, stderr)

        # E/F: required API context is checked before any request.
        env = base_env(policy)
        env.pop("GITLAB_RESOURCE_GROUP_TOKEN")
        code, stdout, stderr, calls = run(env)
        assert code != 0 and not calls
        assert_no_marker(stdout, stderr)

        env = base_env(policy)
        env.pop("CI_PROJECT_ID")
        code, stdout, stderr, calls = run(env)
        assert code != 0 and not calls
        assert_no_marker(stdout, stderr)

    print("GitLab resource group policy offline tests: PASS")


if __name__ == "__main__":
    main()
