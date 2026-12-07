#!/usr/bin/env python3
"""Initialize the private persistent B1 OAuth token state without network access."""

import argparse
import re
import sys
from pathlib import Path

from b1_auth_state import (
    AuthStateError,
    load_auth_state,
    normalized_auth_state_path,
    resolve_auth_credentials,
)


def read_env_file(path):
    values = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise RuntimeError(f"Cannot read env file ({type(error).__name__})") from None
    for line_number, raw_line in enumerate(lines, 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise RuntimeError(f"Invalid env-file assignment at line {line_number}")
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or name in values:
            raise RuntimeError(f"Invalid or duplicate env-file key at line {line_number}")
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise RuntimeError(f"Invalid quoted env value at line {line_number}")
            value = value[1:-1]
        values[name] = value
    return values


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Bootstrap private persistent B1 auth state.")
    parser.add_argument("--env-file", required=True, help="ignored local B1 environment file")
    parser.add_argument(
        "--auth-state-file", default=str(normalized_auth_state_path()),
        help="private state path (default: ~/.local/state/saddallar-sre/b1-auth.json)",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        state_path = normalized_auth_state_path(args.auth_state_file)
        current = load_auth_state(state_path)
        if current is not None:
            print("B1 auth state is already initialized; it was left unchanged.")
            return 0
        values = read_env_file(args.env_file)
        if not values.get("ACCESS_TOKEN", "").strip() or not values.get("REFRESH_TOKEN", "").strip():
            print("ERROR: ACCESS_TOKEN and REFRESH_TOKEN are required for initial bootstrap.", file=sys.stderr)
            return 2
        resolve_auth_credentials(
            state_path,
            env_access=values["ACCESS_TOKEN"].strip(),
            env_refresh=values["REFRESH_TOKEN"].strip(),
        )
    except (AuthStateError, RuntimeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    print("B1 auth state initialized with private permissions; no credential values were printed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
