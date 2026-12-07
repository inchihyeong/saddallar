#!/usr/bin/env python3
"""Run one B1 capacity pass per requested rate, stopping at the first unsafe result."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from b1_auth_state import (
    AuthRefreshError,
    AuthStateError,
    AuthStateInvalidError,
    AuthStatePersistError,
    decode_jwt_identity,
    load_auth_state,
    normalized_auth_state_path,
    persist_auth_state,
    refresh_auth_tokens as refresh_auth_tokens_shared,
    resolve_auth_credentials,
    validate_credentials,
)
from sre_safety import (
    SreInputError,
    parse_duration_seconds,
    require_token_ttl,
    validate_base_url,
    validate_run_id,
    validate_system_profile,
)


SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[2]
SINGLE_RUNNER = SCRIPT_DIR / "run-b1-capacity.py"
RESULTS_ROOT = REPO_ROOT / "tests" / "sre" / "results"
SAFE_PARENT_ENV_KEYS = (
    "PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "PROMETHEUS_URL",
)
CAMPAIGN_ACCESS_TOKEN_ENV = "SRE_B1_CURRENT_ACCESS_TOKEN"


class CampaignError(RuntimeError):
    """Safe campaign input or runner error."""


class TokenRefreshError(CampaignError):
    """Refresh failed; message never contains credential or response data."""


def decode_jwt_subject(token):
    """Read a JWT subject for identity comparison; this does not verify signatures."""
    try:
        subject, _expiration = decode_jwt_identity(token)
        return subject
    except AuthStateError:
        raise TokenRefreshError("JWT subject is unavailable for identity verification") from None


def refresh_auth_tokens(base_url, refresh_token, *, opener_factory=None):
    """Call the existing cookie-based refresh contract without exposing credentials."""
    try:
        return refresh_auth_tokens_shared(base_url, refresh_token, opener_factory=opener_factory)
    except AuthRefreshError as error:
        raise TokenRefreshError(str(error)) from None


def access_token_has_ttl(access_token, required_seconds, safety_margin_seconds, now_epoch):
    try:
        require_token_ttl(
            access_token, required_seconds, safety_margin_seconds, now_epoch=now_epoch,
        )
        return True
    except SreInputError:
        return False


def ensure_fresh_access_token(
    access_token, refresh_token, *, base_url, required_seconds, safety_margin_seconds,
    refresh_client=None, now_epoch=None,
):
    """Refresh only when the current access token cannot cover one complete run."""
    fixed_now = now_epoch is not None
    now_epoch = time.time() if now_epoch is None else now_epoch
    if access_token_has_ttl(access_token, required_seconds, safety_margin_seconds, now_epoch):
        return access_token, refresh_token, False, False
    if refresh_client is None:
        refresh_client = refresh_auth_tokens
    if not refresh_token:
        raise TokenRefreshError("TOKEN_REFRESH_FAILED: REFRESH_TOKEN is required when access TTL is insufficient")
    try:
        new_access_token, new_refresh_token = refresh_client(base_url, refresh_token)
        if not isinstance(new_access_token, str) or not new_access_token:
            raise TokenRefreshError("refresh response did not contain accessToken")
        if not isinstance(new_refresh_token, str) or not new_refresh_token:
            raise TokenRefreshError("refresh response did not rotate refreshToken")
        if decode_jwt_subject(access_token) != decode_jwt_subject(new_access_token):
            raise TokenRefreshError("refreshed access token subject did not match the current B1 identity")
        validate_credentials(new_access_token, new_refresh_token, decode_jwt_subject(access_token))
        require_token_ttl(
            new_access_token, required_seconds, safety_margin_seconds,
            now_epoch=now_epoch if fixed_now else time.time(),
        )
    except TokenRefreshError:
        raise
    except Exception as error:
        raise TokenRefreshError(f"TOKEN_REFRESH_FAILED: refresh failed ({type(error).__name__})") from None
    return new_access_token, new_refresh_token, True, True


def write_refresh_failure_artifacts(results_root, run_id, rate, duration, profile, refresh_metadata):
    result_dir = Path(results_root) / run_id
    try:
        result_dir.mkdir(parents=True, mode=0o700, exist_ok=False)
    except FileExistsError:
        return False
    metadata = {
        "schema_version": 1,
        "experiment": "B1 authenticated Chat-list workload capacity",
        "run_id": run_id,
        "system_profile": profile,
        "rate": rate,
        "duration": duration,
        "run_status": "INVALID",
        "stop_reasons": [refresh_metadata.get("auth_failure_reason", "TOKEN_REFRESH_FAILED")],
        **refresh_metadata,
    }
    summary = {
        "schema_version": 1,
        "run_id": run_id,
        "system_profile": profile,
        "rate": rate,
        "duration": duration,
        "run_status": "INVALID",
        "stop_reasons": [refresh_metadata.get("auth_failure_reason", "TOKEN_REFRESH_FAILED")],
        **refresh_metadata,
    }
    for name, payload in (("metadata.json", metadata), ("metrics-summary.json", summary)):
        path = result_dir / name
        with path.open("x", encoding="utf-8") as output:
            json.dump(payload, output, indent=2, sort_keys=True)
            output.write("\n")
        path.chmod(0o600)
    return True


def parse_rates(raw):
    parts = raw.split(",")
    if not parts or any(not part.strip() for part in parts):
        raise CampaignError("--rates must be a comma-separated list of positive integers")
    try:
        rates = [int(part.strip()) for part in parts]
    except ValueError:
        raise CampaignError("--rates must be a comma-separated list of positive integers") from None
    if any(rate <= 0 for rate in rates):
        raise CampaignError("--rates must be a comma-separated list of positive integers")
    if len(set(rates)) != len(rates):
        raise CampaignError("--rates must not contain duplicate rates")
    return rates


def build_run_id(prefix, rate):
    try:
        return validate_run_id(f"{prefix}-r{rate}")
    except SreInputError as error:
        raise CampaignError(f"Invalid campaign run ID prefix: {error}") from None


def campaign_stop_reason(exit_code, summary):
    if not isinstance(summary, dict):
        return "INVALID: metrics summary missing or unreadable"
    status = summary.get("run_status")
    reasons = summary.get("stop_reasons")
    if status != "PASS":
        return f"{status or 'INVALID'}: {', '.join(reasons) if isinstance(reasons, list) else 'no result details'}"
    k6 = summary.get("k6")
    if not isinstance(k6, dict):
        return "INVALID: k6 result missing from metrics summary"
    if exit_code != 0 or k6.get("nonzero_exit"):
        return "K6_NONZERO_EXIT_OR_THRESHOLD_FAILURE"
    dropped = k6.get("dropped_iterations")
    if not isinstance(dropped, (int, float)) or dropped != 0:
        return "DROPPED_ITERATIONS_NONZERO_OR_UNKNOWN"
    failures = k6.get("client_failure_count")
    if not isinstance(failures, (int, float)) or failures > 0:
        return "CLIENT_FAILURE_OBSERVED_OR_UNKNOWN"
    return None


def load_metrics_summary(path):
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def redact_child_output(value, secrets):
    text = value if isinstance(value, str) else ""
    for secret in secrets:
        if isinstance(secret, str) and secret:
            text = text.replace(secret, "[REDACTED_SECRET]")
    text = re.sub(
        r"(?im)authorization\s*:\s*(?:bearer\s+)?[^\r\n]*",
        "Authorization: [REDACTED]", text,
    )
    text = re.sub(
        r"(?i)\b(?:ACCESS_TOKEN|REFRESH_TOKEN)\s*[:=]\s*[^\s,;]+",
        "[REDACTED_CREDENTIAL]", text,
    )
    return text


def write_runner_child_log(result_dir, completed, secrets):
    result_dir = Path(result_dir)
    result_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    log_path = result_dir / "runner-child.log"
    sections = []
    for label, value in (("stdout", getattr(completed, "stdout", "")),
                         ("stderr", getattr(completed, "stderr", ""))):
        safe_text = redact_child_output(value, secrets)
        sections.append(f"[{label}]\n{safe_text[-12000:]}")
    k6_log = result_dir / "k6.log"
    if k6_log.is_file():
        try:
            k6_text = k6_log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            k6_text = ""
        safe_text = redact_child_output(k6_text, secrets)
        sections.append(f"[single-runner k6.log]\n{safe_text[-12000:]}")
    try:
        with log_path.open("x", encoding="utf-8") as output:
            output.write("\n\n".join(sections).rstrip() + "\n")
        log_path.chmod(0o600)
    except FileExistsError:
        return log_path
    return log_path


def child_error_diagnostic(completed, secrets, result_dir):
    candidates = [getattr(completed, "stderr", ""), getattr(completed, "stdout", "")]
    k6_log = Path(result_dir) / "k6.log"
    if k6_log.is_file():
        try:
            candidates.insert(0, k6_log.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    for candidate in candidates:
        text = redact_child_output(candidate, secrets)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines:
            continue
        useful = [
            line for line in lines
            if not line.startswith(("Traceback (most recent call last):", "File \""))
        ]
        selected = (useful or lines)[-1]
        return selected[:400]
    return None


def safe_campaign_environment(source=None):
    source = os.environ if source is None else source
    return {key: source[key] for key in SAFE_PARENT_ENV_KEYS if key in source}


def read_campaign_env_file(path):
    values = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise CampaignError(f"Cannot read B1 env file ({type(error).__name__})") from None
    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise CampaignError(f"Invalid B1 env-file assignment at line {line_number}")
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or name in values:
            raise CampaignError(f"Invalid or duplicate B1 env-file key at line {line_number}")
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise CampaignError(f"Invalid quoted B1 env value at line {line_number}")
            value = value[1:-1]
        values[name] = value
    return values


def run_ttl_requirements(values, duration):
    try:
        duration_seconds = parse_duration_seconds(duration, "DURATION")
        http_timeout = values.get("HTTP_TIMEOUT", "10s") or "10s"
        http_timeout_seconds = parse_duration_seconds(http_timeout, "HTTP_TIMEOUT")
        graceful_stop = values.get("GRACEFUL_STOP", "") or http_timeout
        graceful_seconds = parse_duration_seconds(graceful_stop, "GRACEFUL_STOP")
        safety_margin = values.get("TOKEN_SAFETY_MARGIN", "60s") or "60s"
        safety_margin_seconds = parse_duration_seconds(safety_margin, "TOKEN_SAFETY_MARGIN")
    except SreInputError as error:
        raise CampaignError(str(error)) from None
    # Match the single runner's allowance for setup requests and graceful stop.
    expected_seconds = duration_seconds + graceful_seconds + 2 * http_timeout_seconds
    return expected_seconds, safety_margin_seconds


def run_campaign(
    args, *, process_runner=None, sleep_fn=None, now=None, epoch_clock=None,
    refresh_client=None, results_root=RESULTS_ROOT, parent_env=None,
):
    process_runner = subprocess.run if process_runner is None else process_runner
    sleep_fn = time.sleep if sleep_fn is None else sleep_fn
    epoch_clock = time.time if epoch_clock is None else epoch_clock
    rates = parse_rates(args.rates)
    if args.cooldown < 0:
        raise CampaignError("--cooldown must be zero or greater")
    prefix = args.run_id_prefix
    if not prefix:
        timestamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
        prefix = f"B1-{timestamp}"
    # Validate before starting the first process; generated per-rate IDs are unique.
    for rate in rates:
        build_run_id(prefix, rate)

    values = read_campaign_env_file(args.env_file)
    try:
        validate_base_url(
            values.get("BASE_URL", ""),
            allow_prod=values.get("SRE_ALLOW_PROD", ""),
            expected_host=values.get("EXPECTED_HOST", ""),
        )
        profile = validate_system_profile(values.get("SRE_SYSTEM_PROFILE", ""))
    except SreInputError as error:
        raise CampaignError(str(error)) from None
    auth_state_path = normalized_auth_state_path(getattr(args, "auth_state_file", None))
    try:
        auth = resolve_auth_credentials(
            auth_state_path,
            env_access=values.get("ACCESS_TOKEN", "").strip(),
            env_refresh=values.get("REFRESH_TOKEN", "").strip(),
        )
    except AuthStatePersistError as error:
        first_run_id = build_run_id(prefix, rates[0])
        write_refresh_failure_artifacts(
            results_root, first_run_id, rates[0], args.duration, profile,
            {
                "token_refresh_attempted": False,
                "token_refresh_succeeded": False,
                "token_refresh_count": 0,
                "auth_source": "ENV_BOOTSTRAP",
                "auth_state_updated": False,
                "auth_failure_reason": "TOKEN_STATE_PERSIST_FAILED",
                "token_state_risk": "credential persistence failed before workload; no k6 process was started",
            },
        )
        print(f"Stopped before rate {rates[0]}: INVALID: TOKEN_STATE_PERSIST_FAILED ({type(error).__name__})", file=sys.stderr)
        return 2
    except AuthStateError as error:
        raise CampaignError(str(error)) from None
    current_access_token = auth["access_token"]
    current_refresh_token = auth["refresh_token"]
    current_subject = auth["subject"]
    current_auth_source = auth["auth_source"]
    auth_state_updated = auth["auth_state_updated"]
    if not current_refresh_token:
        raise CampaignError("REFRESH_TOKEN is required in auth state or the B1 env file for campaigns")
    expected_seconds, safety_margin_seconds = run_ttl_requirements(values, args.duration)
    base_url = values.get("BASE_URL", "").rstrip("/")
    refresh_attempt_count = 0

    for index, rate in enumerate(rates):
        run_id = build_run_id(prefix, rate)
        result_dir = Path(results_root) / run_id
        if result_dir.exists():
            print(f"Stopped before rate {rate}: result directory already exists; refusing to overwrite", file=sys.stderr)
            return 2

        attempted = not access_token_has_ttl(
            current_access_token, expected_seconds, safety_margin_seconds, epoch_clock(),
        )
        succeeded = False
        if attempted:
            refresh_attempt_count += 1
            try:
                current_access_token, current_refresh_token, _attempted, succeeded = ensure_fresh_access_token(
                    current_access_token,
                    current_refresh_token,
                    base_url=base_url,
                    required_seconds=expected_seconds,
                    safety_margin_seconds=safety_margin_seconds,
                    refresh_client=refresh_client,
                    now_epoch=epoch_clock(),
                )
                try:
                    persist_auth_state(
                        current_access_token, current_refresh_token, current_subject, auth_state_path,
                    )
                except AuthStateError:
                    refresh_metadata = {
                        "token_refresh_attempted": True,
                        "token_refresh_succeeded": True,
                        "token_refresh_count": refresh_attempt_count,
                        "auth_source": "CAMPAIGN_MEMORY",
                        "auth_state_updated": False,
                        "auth_failure_reason": "TOKEN_STATE_PERSIST_FAILED",
                        "token_state_risk": "refresh response rotated credentials; previous refresh token may be revoked",
                    }
                    write_refresh_failure_artifacts(
                        results_root, run_id, rate, args.duration, profile, refresh_metadata,
                    )
                    print(
                        f"Stopped before rate {rate}: INVALID: TOKEN_STATE_PERSIST_FAILED; "
                        "the rotated refresh credential may not be recoverable",
                        file=sys.stderr,
                    )
                    return 2
                current_auth_source = "CAMPAIGN_MEMORY"
                auth_state_updated = True
            except TokenRefreshError as error:
                refresh_metadata = {
                    "token_refresh_attempted": True,
                    "token_refresh_succeeded": False,
                    "token_refresh_count": refresh_attempt_count,
                    "auth_source": current_auth_source,
                    "auth_state_updated": auth_state_updated,
                    "auth_failure_reason": "TOKEN_REFRESH_FAILED",
                }
                write_refresh_failure_artifacts(
                    results_root, run_id, rate, args.duration, profile, refresh_metadata,
                )
                print(f"Stopped before rate {rate}: INVALID: TOKEN_REFRESH_FAILED ({type(error).__name__})", file=sys.stderr)
                return 2

        refresh_metadata = {
            "token_refresh_attempted": attempted,
            "token_refresh_succeeded": succeeded,
            "token_refresh_count": refresh_attempt_count,
            "auth_source": current_auth_source,
            "auth_state_updated": auth_state_updated,
        }
        command = [
            sys.executable,
            str(SINGLE_RUNNER),
            "--env-file", str(Path(args.env_file)),
            "--rate", str(rate),
            "--duration", args.duration,
            "--run-id", run_id,
            "--auth-state-file", str(auth_state_path),
        ]
        if args.prometheus_url:
            command.extend(["--prometheus-url", args.prometheus_url])
        if args.prometheus_step:
            command.extend(["--prometheus-step", args.prometheus_step])
        if args.allow_without_prometheus:
            command.append("--allow-without-prometheus")
        child_access_token = current_access_token
        child_env = safe_campaign_environment(parent_env)
        child_env[CAMPAIGN_ACCESS_TOKEN_ENV] = current_access_token
        child_env["SRE_TOKEN_REFRESH_ATTEMPTED"] = str(attempted).lower()
        child_env["SRE_TOKEN_REFRESH_SUCCEEDED"] = str(succeeded).lower()
        child_env["SRE_TOKEN_REFRESH_COUNT"] = str(refresh_attempt_count)
        child_env["SRE_AUTH_STATE_UPDATED"] = str(auth_state_updated).lower()
        try:
            completed = process_runner(
                command,
                env=child_env,
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception as error:
            print(f"Stopped before rate {rate}: runner launch failed ({type(error).__name__})", file=sys.stderr)
            return 2

        child_secrets = [current_access_token, current_refresh_token]
        try:
            rotated_state = load_auth_state(auth_state_path)
            if rotated_state is not None:
                child_secrets.extend((rotated_state["access_token"], rotated_state["refresh_token"]))
        except AuthStateError:
            pass
        child_log_path = write_runner_child_log(result_dir, completed, child_secrets)

        summary_path = result_dir / "metrics-summary.json"
        try:
            refreshed_state = load_auth_state(auth_state_path)
            if refreshed_state is not None:
                if refreshed_state["subject"] != current_subject:
                    raise AuthStateInvalidError("AUTH_STATE_INVALID: persistent B1 subject changed during campaign")
                if refreshed_state["access_token"] != child_access_token:
                    current_auth_source = "CAMPAIGN_MEMORY"
                    refresh_attempt_count += 1
                current_access_token = refreshed_state["access_token"]
                current_refresh_token = refreshed_state["refresh_token"]
                auth_state_updated = False
        except AuthStateError as error:
            print(f"Stopped after rate {rate}: {type(error).__name__}; auth state is invalid", file=sys.stderr)
            return 2
        summary = load_metrics_summary(summary_path)
        reason = campaign_stop_reason(completed.returncode, summary)
        if reason:
            summary_reasons = summary.get("stop_reasons") if isinstance(summary, dict) else None
            summary_missing = summary is None or (
                isinstance(summary_reasons, list)
                and "K6_SUMMARY_MISSING_OR_INVALID" in summary_reasons
            )
            if summary_missing:
                diagnostic = child_error_diagnostic(
                    completed,
                    child_secrets,
                    result_dir,
                )
                if diagnostic:
                    reason += f"; child diagnostic: {diagnostic}; see {child_log_path.name}"
            print(f"Stopped after rate {rate}: {reason}", file=sys.stderr)
            return 1 if completed.returncode != 0 or summary else 2
        print(f"Completed rate {rate}: PASS ({run_id})")
        if index < len(rates) - 1 and args.cooldown:
            sleep_fn(args.cooldown)
    return 0


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run a bounded B1 capacity rate campaign.")
    parser.add_argument("--env-file", required=True)
    parser.add_argument(
        "--auth-state-file", default=str(normalized_auth_state_path()),
        help="private persistent B1 auth state (default: ~/.local/state/saddallar-sre/b1-auth.json)",
    )
    parser.add_argument("--rates", required=True, help="comma-separated offered rates, e.g. 5,10,20,40,80")
    parser.add_argument("--duration", required=True, help="duration for each rate, e.g. 180s")
    parser.add_argument("--cooldown", type=float, default=60, help="seconds between PASS runs (default: 60)")
    parser.add_argument("--run-id-prefix", help="safe prefix; per-rate IDs append -rRATE")
    parser.add_argument("--prometheus-url", help="optional URL override passed to each single run")
    parser.add_argument("--prometheus-step", default="15s")
    parser.add_argument("--allow-without-prometheus", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    try:
        return run_campaign(parse_args(argv))
    except CampaignError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
