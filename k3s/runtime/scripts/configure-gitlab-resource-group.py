#!/usr/bin/env python3
"""Reconcile the GitLab process mode for the shared runtime resource group.

This is an operator-run administrative helper. It deliberately performs no
Kubernetes operation and never prints the API token or response body.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


DESIRED_PROCESS_MODE = "oldest_first"
SUPPORTED_PROCESS_MODES = {
    "unordered",
    "oldest_first",
    "newest_first",
    "newest_ready_first",
}
POLICY_KEYS = {
    "RUNTIME_RESOURCE_GROUP_KEY",
    "RUNTIME_RESOURCE_GROUP_PROCESS_MODE",
}


def fail(message: str) -> "NoReturn":
    print(message, file=sys.stderr)
    raise SystemExit(1)


def read_policy() -> tuple[str, str]:
    script_path = Path(__file__).resolve()
    repository_root = script_path.parents[3]
    default_path = repository_root / "k3s" / "runtime" / "gitlab" / "resource-group-policy.env"
    policy_path = Path(os.environ.get("RUNTIME_RESOURCE_GROUP_POLICY_FILE", str(default_path)))

    try:
        raw_lines = policy_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        fail(f"Unable to read resource group policy: {exc.strerror or 'file error'}")

    values: dict[str, str] = {}
    for line_number, line in enumerate(raw_lines, start=1):
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            fail(f"Invalid resource group policy line: {line_number}")
        key, value = line.split("=", 1)
        if key not in POLICY_KEYS:
            fail(f"Unknown resource group policy key: {key}")
        if key in values:
            fail(f"Duplicate resource group policy key: {key}")
        if not value:
            fail(f"Empty resource group policy value: {key}")
        values[key] = value

    if set(values) != POLICY_KEYS:
        missing = sorted(POLICY_KEYS - set(values))
        fail(f"Missing resource group policy key: {missing[0]}")

    resource_group_key = values["RUNTIME_RESOURCE_GROUP_KEY"]
    process_mode = values["RUNTIME_RESOURCE_GROUP_PROCESS_MODE"]
    if not resource_group_key:
        fail("Resource group policy key is empty.")
    if process_mode != DESIRED_PROCESS_MODE:
        fail(f"Unsupported resource group process mode: {process_mode}")
    return resource_group_key, process_mode


def required_environment(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        fail(f"Missing required environment variable: {name}")
    return value


def api_request(
    method: str,
    url: str,
    token: str,
    form: dict[str, str] | None = None,
) -> tuple[int, object | None]:
    data = None
    headers = {"PRIVATE-TOKEN": token, "Accept": "application/json"}
    if form is not None:
        data = urlencode(form).encode("ascii")
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=15) as response:
            status = response.status
            body = response.read()
    except HTTPError as exc:
        # Do not read or print the response body: it can contain sensitive
        # proxy/API diagnostics. The status is sufficient for a safe failure.
        return exc.code, None
    except (URLError, TimeoutError, OSError) as exc:
        fail(f"GitLab resource group API request failed: {exc.reason if isinstance(exc, URLError) else 'I/O error'}")

    try:
        return status, json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, None


def main() -> None:
    resource_group_key, desired_mode = read_policy()
    api_base = required_environment("CI_API_V4_URL").rstrip("/")
    project_id = required_environment("CI_PROJECT_ID")
    token = required_environment("GITLAB_RESOURCE_GROUP_TOKEN")

    encoded_project = quote(project_id, safe="")
    encoded_key = quote(resource_group_key, safe="")
    endpoint = f"{api_base}/projects/{encoded_project}/resource_groups/{encoded_key}"

    status, payload = api_request("GET", endpoint, token)
    if status == 404:
        fail(
            f"{resource_group_key} resource group does not exist. "
            f"Ensure a pipeline containing resource_group: {resource_group_key} has been created first."
        )
    if status < 200 or status >= 300:
        fail(f"Resource group GET failed with HTTP status {status}.")
    if not isinstance(payload, dict):
        fail("Resource group GET returned an unsupported response.")
    if payload.get("key") != resource_group_key:
        fail("Resource group GET returned a mismatched key.")

    current_mode = payload.get("process_mode")
    if current_mode not in SUPPORTED_PROCESS_MODES:
        fail("Resource group GET returned an unsupported process mode.")

    print(f"Resource group: {resource_group_key}")
    print(f"Current process mode: {current_mode}")
    print(f"Desired process mode: {desired_mode}")

    if current_mode != desired_mode:
        status, _ = api_request(
            "PUT",
            endpoint,
            token,
            {"process_mode": desired_mode},
        )
        if status < 200 or status >= 300:
            fail(f"Resource group process mode update failed with HTTP status {status}.")
        print("Resource group process mode updated.")
    else:
        print("Resource group process mode already matches desired state.")

    status, payload = api_request("GET", endpoint, token)
    if status < 200 or status >= 300:
        fail(f"Resource group verification GET failed with HTTP status {status}.")
    if not isinstance(payload, dict) or payload.get("key") != resource_group_key:
        fail("Resource group verification returned a mismatched key.")
    if payload.get("process_mode") != desired_mode:
        fail("Resource group process mode verification failed.")
    print(f"Resource group process mode verified: {desired_mode}")


if __name__ == "__main__":
    main()
