"""Validate the Redis GitLab File variable without evaluating or exposing it."""

import sys
from pathlib import Path

SECRET_KEY = "password"
# Existing live credentials must remain usable. Sixteen random bytes still
# provides 128-bit entropy; operators should use 32 bytes or more for new keys.
MIN_PASSWORD_BYTES = 16


def validate(raw: bytes) -> None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("redis prod secret: use UTF-8 encoding.") from None

    if "\r" in text or text.startswith("\ufeff"):
        raise ValueError("redis prod secret: use LF line endings and UTF-8 without BOM.")

    values: dict[str, str] = {}
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip() or line.startswith("#"):
            continue

        key, separator, value = line.partition("=")
        location = f"redis prod secret: line {number}"
        if not separator or key != SECRET_KEY:
            # Never echo an unknown key: a malformed input can contain a secret.
            raise ValueError(f"{location}: expected the password KEY=value entry.")
        if key in values:
            raise ValueError(f"{location}: duplicate password entry.")
        if not value or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError(f"{location}: password must be nonempty and contain no whitespace/control characters.")
        if any(char in value for char in "<>\"'`$"):
            raise ValueError(f"{location}: password contains a placeholder, quote or shell expression.")
        values[key] = value

    if set(values) != {SECRET_KEY}:
        raise ValueError("redis prod secret: exactly one password entry is required.")
    if len(values[SECRET_KEY].encode("utf-8")) < MIN_PASSWORD_BYTES:
        raise ValueError(
            f"redis prod secret: password must be at least {MIN_PASSWORD_BYTES} UTF-8 bytes."
        )


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: validate_secret_env.py SECRET_FILE", file=sys.stderr)
        return 1
    try:
        validate(Path(sys.argv[1]).read_bytes())
    except OSError:
        print("Cannot read Redis runtime secret file; check path and permissions.", file=sys.stderr)
        return 1
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
