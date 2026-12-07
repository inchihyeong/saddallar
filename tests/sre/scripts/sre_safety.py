"""Shared safety and input validation for SRE tools."""

import base64
import json
import math
import os
import re
import time
from urllib.parse import urlsplit


PROD_HOSTS = frozenset({"api.saddallar.site"})
SYSTEM_PROFILES = frozenset({"low-cost", "ha"})
DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h)")


class SreInputError(ValueError):
    """Input failed an SRE harness safety check."""


def required_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise SreInputError(f"Missing required environment variable: {name}")
    return value


def validate_base_url(raw_url, allow_prod=None, expected_host=None):
    try:
        parts = urlsplit(raw_url)
        hostname = (parts.hostname or "").lower()
        port = parts.port
    except ValueError as error:
        raise SreInputError("BASE_URL is malformed") from error

    if (
        parts.scheme.lower() != "https"
        or not hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise SreInputError("BASE_URL must be an HTTPS URL without credentials, query, or fragment")
    if port is not None and not 1 <= port <= 65535:
        raise SreInputError("BASE_URL has an invalid port")

    allow_prod = os.environ.get("SRE_ALLOW_PROD", "") if allow_prod is None else allow_prod
    canonical_host = hostname.rstrip(".")
    if canonical_host in PROD_HOSTS and allow_prod != "true":
        raise SreInputError("Refusing production host; set SRE_ALLOW_PROD=true only for an approved run")

    expected_host = os.environ.get("EXPECTED_HOST", "") if expected_host is None else expected_host
    if expected_host and hostname != expected_host.strip().lower():
        raise SreInputError("BASE_URL host does not match EXPECTED_HOST")

    return raw_url.rstrip("/")


def validate_system_profile(value=None):
    profile = (value if value is not None else required_env("SRE_SYSTEM_PROFILE")).strip()
    if profile not in SYSTEM_PROFILES:
        raise SreInputError("SRE_SYSTEM_PROFILE must be low-cost or ha")
    return profile


def parse_duration_seconds(value, name="duration"):
    if not isinstance(value, str) or not value:
        raise SreInputError(f"{name} must use units such as 60s, 90s, or 3m")

    factors = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}
    position = 0
    total = 0.0
    for match in DURATION_PART.finditer(value):
        if match.start() != position:
            raise SreInputError(f"{name} must use units such as 60s, 90s, or 3m")
        amount = float(match.group(1))
        if not math.isfinite(amount) or amount <= 0:
            raise SreInputError(f"{name} must be positive")
        total += amount * factors[match.group(2)]
        position = match.end()

    if position != len(value) or position == 0 or not math.isfinite(total) or total <= 0:
        raise SreInputError(f"{name} must use units such as 60s, 90s, or 3m")
    return total


def decode_jwt_exp(token):
    """Read exp for local preflight only; this does not authenticate the JWT."""
    try:
        parts = token.split(".")
        if len(parts) != 3 or not all(parts):
            raise ValueError
        decoded = []
        for segment in parts:
            padded = segment + "=" * (-len(segment) % 4)
            decoded.append(base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True))
        header = json.loads(decoded[0].decode("utf-8"))  # Structure only; signature is not verified here.
        payload = json.loads(decoded[1].decode("utf-8"))
        if not isinstance(header, dict) or not isinstance(payload, dict) or not decoded[2]:
            raise ValueError
        exp = payload.get("exp")
        if isinstance(exp, bool) or not isinstance(exp, (int, float)) or not math.isfinite(exp) or exp <= 0:
            raise ValueError
        return float(exp)
    except (ValueError, TypeError, UnicodeError, json.JSONDecodeError):
        raise SreInputError("ACCESS_TOKEN is not a decodable JWT with a numeric exp claim") from None


def require_token_ttl(token, expected_duration_seconds, safety_margin_seconds=60, now_epoch=None):
    exp = decode_jwt_exp(token)
    now = time.time() if now_epoch is None else now_epoch
    if exp - now <= expected_duration_seconds + safety_margin_seconds:
        raise SreInputError("ACCESS_TOKEN expires before the expected run, graceful stop, and safety margin")
    return exp


def validate_run_id(value=None, *, compact=False):
    run_id = (value if value is not None else required_env("RUN_ID")).strip()
    pattern = r"[a-z0-9]{4,8}" if compact else r"[A-Za-z0-9._-]{1,80}"
    if not re.fullmatch(pattern, run_id):
        if compact:
            raise SreInputError("RUN_ID for DB switchover must be 4-8 lowercase letters or digits")
        raise SreInputError("RUN_ID may contain only letters, numbers, dot, underscore, and hyphen")
    return run_id
