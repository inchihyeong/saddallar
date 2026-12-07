"""Validate prod runtime env files without evaluating shell syntax or exposing values."""

import base64
import binascii
import re
import sys
from collections.abc import Callable
from pathlib import Path

CONFIG_KEYS = {
    "SPRING_PROFILES_ACTIVE",
    "SECURE",
    "SPRING_DATASOURCE_URL",
    "KAFKA_BOOTSTRAP_SERVERS",
    "SPRING_DATA_REDIS_HOST",
    "SPRING_DATA_REDIS_PORT",
    "SPRING_DATA_REDIS_USERNAME",
    "APP_CORS_ALLOWED_ORIGINS",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_REDIRECT_URI",
    "KIS_URL",
    "APPKEY_ENC_CURRENT_KEY_ID",
    "AI_OUTBOX_RELAY_ENABLED",
    "AI_CHAT_EVENTS_CONSUMER_ENABLED",
    "AI_NOTIFICATIONS_ENABLED",
    "AI_JOB_WATCHDOG_ENABLED",
}
# Allowed but not required: tuning knobs whose absence means the application default.
OPTIONAL_CONFIG_KEYS = {
    "AI_OUTBOX_RELAY_BATCH_SIZE",
    "AI_OUTBOX_RELAY_POLL_DELAY_MS",
    "ORDER_NOTIFICATION_WRITE_ENABLED",
    "ORDER_NOTIFICATION_PUBLISHER_ENABLED",
}
# Optional feature switches: when present they must be true or false.
OPTIONAL_BOOLEAN_CONFIG_KEYS = {
    "ORDER_NOTIFICATION_WRITE_ENABLED",
    "ORDER_NOTIFICATION_PUBLISHER_ENABLED",
}
POSITIVE_INT_CONFIG_KEYS = {
    "AI_OUTBOX_RELAY_BATCH_SIZE",
    "AI_OUTBOX_RELAY_POLL_DELAY_MS",
}
SECRET_KEYS = {
    "JWT_SECRET",
    "GOOGLE_CLIENT_SECRET",
}

KEY_ID_PATTERN = re.compile(r"v[1-9][0-9]{0,30}\Z")
KEY_ENV_PATTERN = re.compile(r"APPKEY_ENC_KEY_V[1-9][0-9]{0,30}\Z")
BOOLEAN_CONFIG_KEYS = {
    "SECURE",
    "AI_OUTBOX_RELAY_ENABLED",
    "AI_CHAT_EVENTS_CONSUMER_ENABLED",
    "AI_NOTIFICATIONS_ENABLED",
    "AI_JOB_WATCHDOG_ENABLED",
}


def parse_env(
        raw: bytes,
        is_allowed_key: Callable[[str], bool],
        required_keys: set[str],
        label: str,
) -> dict[str, str]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{label}: use UTF-8 encoding.") from None

    # Reject rather than normalize: kubectl must receive exactly what we validate.
    if "\r" in text or text.startswith("\ufeff"):
        raise ValueError(f"{label}: use LF line endings and UTF-8 without BOM.")

    values = {}
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip() or line.startswith("#"):
            continue

        key, separator, value = line.partition("=")
        location = f"{label}: line {number}"
        if not separator or not is_allowed_key(key):
            # Do not print unknown keys: a malformed line can contain a secret.
            raise ValueError(f"{location}: expected an allowed KEY=value entry.")
        if key in values:
            raise ValueError(f"{location}: duplicate {key}.")
        if not value or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError(f"{location}: {key} must be nonempty and contain no whitespace/control characters.")
        if any(char in value for char in "<>\"'`$"):
            raise ValueError(f"{location}: {key} contains a placeholder, quote or shell expression.")
        values[key] = value

    missing = required_keys - values.keys()
    if missing:
        raise ValueError(f"{label}: missing keys: {', '.join(sorted(missing))}.")
    return values


def is_encryption_key_name(key: str) -> bool:
    return KEY_ENV_PATTERN.fullmatch(key) is not None


def validate_port(value: str) -> None:
    try:
        port = int(value)
    except ValueError:
        raise ValueError("SPRING_DATA_REDIS_PORT must be a valid numeric port.") from None
    if not 1 <= port <= 65535:
        raise ValueError("SPRING_DATA_REDIS_PORT must be a valid numeric port.")


def validate_encryption_key(name: str, value: str) -> None:
    try:
        decoded = base64.b64decode(value.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error):
        raise ValueError(f"{name} must be canonical standard Base64 for a 32-byte key.") from None

    if len(decoded) != 32 or base64.b64encode(decoded).decode("ascii") != value:
        raise ValueError(f"{name} must be canonical standard Base64 for a 32-byte key.")


def validate(config_raw: bytes, secret_raw: bytes) -> None:
    config = parse_env(
        config_raw,
        lambda key: key in CONFIG_KEYS or key in OPTIONAL_CONFIG_KEYS,
        CONFIG_KEYS,
        "prod.config.env",
    )
    secret = parse_env(
        secret_raw,
        lambda key: key in SECRET_KEYS or is_encryption_key_name(key),
        SECRET_KEYS,
        "prod.secret.env",
    )

    if config["SPRING_PROFILES_ACTIVE"] != "prod":
        raise ValueError("SPRING_PROFILES_ACTIVE must be prod.")
    for key in BOOLEAN_CONFIG_KEYS | (OPTIONAL_BOOLEAN_CONFIG_KEYS & config.keys()):
        if config[key] not in {"true", "false"}:
            raise ValueError(f"{key} must be true or false.")
    for key in POSITIVE_INT_CONFIG_KEYS & config.keys():
        if not re.fullmatch(r"[1-9][0-9]{0,3}", config[key]):
            raise ValueError(f"{key} must be an integer between 1 and 9999.")
    if not config["SPRING_DATASOURCE_URL"].startswith("jdbc:postgresql://"):
        raise ValueError("SPRING_DATASOURCE_URL must use a jdbc:postgresql:// URL.")
    validate_port(config["SPRING_DATA_REDIS_PORT"])
    if len(secret["JWT_SECRET"].encode("utf-8")) < 32:
        raise ValueError("JWT_SECRET must be at least 32 UTF-8 bytes.")

    current_key_id = config["APPKEY_ENC_CURRENT_KEY_ID"]
    if KEY_ID_PATTERN.fullmatch(current_key_id) is None:
        raise ValueError("APPKEY_ENC_CURRENT_KEY_ID must match v<positive-integer>.")
    current_key_name = "APPKEY_ENC_KEY_" + current_key_id.upper()
    if current_key_name not in secret:
        raise ValueError(f"{current_key_name} is required by APPKEY_ENC_CURRENT_KEY_ID.")

    for name, value in secret.items():
        if is_encryption_key_name(name):
            validate_encryption_key(name, value)


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: validate_env.py CONFIG_FILE SECRET_FILE", file=sys.stderr)
        return 1
    try:
        validate(Path(sys.argv[1]).read_bytes(), Path(sys.argv[2]).read_bytes())
    except OSError:
        print("Cannot read runtime env files; check paths and permissions.", file=sys.stderr)
        return 1
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
