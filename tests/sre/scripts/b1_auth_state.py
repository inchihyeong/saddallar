#!/usr/bin/env python3
"""Private persistent storage for SRE OAuth token chains (B1 default; any state path)."""

import base64
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import stat
import tempfile
from http.cookies import SimpleCookie
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


SCHEMA_VERSION = 1
DEFAULT_STATE_RELATIVE_PATH = Path(".local/state/saddallar-sre/b1-auth.json")
REFRESH_TOKEN_FORBIDDEN = frozenset(" ;,\r\n\t\v\f")
REFRESH_COOKIE_NAME = "refreshToken"
REFRESH_COOKIE_PATH = "/api/v1/auth"
REFRESH_TIMEOUT_SECONDS = 10
REFRESH_RESPONSE_LIMIT_BYTES = 64 * 1024


class AuthStateError(RuntimeError):
    """Safe error whose message never includes credential contents."""


class AuthStateInvalidError(AuthStateError):
    """An existing persistent auth state is corrupt or unsafe."""


class AuthStatePersistError(AuthStateError):
    """A new or rotated credential could not be durably persisted."""


class AuthRefreshError(RuntimeError):
    """Refresh request failed without retaining response secrets or contents."""


class NoRedirectHandler(HTTPRedirectHandler):
    """Do not forward a refresh cookie through redirects."""

    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def default_auth_state_path(home=None):
    home_path = Path.home() if home is None else Path(home)
    return home_path / DEFAULT_STATE_RELATIVE_PATH


def normalized_auth_state_path(path=None):
    state_path = Path(path).expanduser() if path else default_auth_state_path()
    absolute_state_path = Path(os.path.abspath(state_path))
    repo_root = Path(__file__).resolve().parents[3]
    results_root = (repo_root / "tests" / "sre" / "results").resolve()
    for candidate in (absolute_state_path, absolute_state_path.resolve(strict=False)):
        try:
            candidate.relative_to(results_root)
        except ValueError:
            continue
        raise AuthStateInvalidError("AUTH_STATE_INVALID: auth state cannot be stored under experiment results")
    return absolute_state_path


def decode_jwt_identity(access_token):
    """Decode subject/expiration for local checks; signature validation is server-side."""
    try:
        parts = access_token.split(".")
        if len(parts) != 3 or not all(parts):
            raise ValueError
        decoded = []
        for segment in parts:
            padded = segment + "=" * (-len(segment) % 4)
            decoded.append(base64.b64decode(
                padded.encode("ascii"), altchars=b"-_", validate=True,
            ))
        header = json.loads(decoded[0].decode("utf-8"))
        payload = json.loads(decoded[1].decode("utf-8"))
        if not isinstance(header, dict) or not isinstance(payload, dict) or not decoded[2]:
            raise ValueError
        subject = payload.get("sub")
        if isinstance(subject, bool) or not isinstance(subject, (str, int)) or not str(subject):
            raise ValueError
        expiration = payload.get("exp")
        if isinstance(expiration, bool) or not isinstance(expiration, (int, float)):
            raise ValueError
        if not math.isfinite(expiration) or expiration <= 0:
            raise ValueError
        return str(subject), float(expiration)
    except (AttributeError, ValueError, TypeError, UnicodeError, OverflowError, json.JSONDecodeError):
        raise AuthStateInvalidError("AUTH_STATE_INVALID: access token is not a decodable JWT with sub and exp") from None


def validate_refresh_token(refresh_token):
    if (
        not isinstance(refresh_token, str)
        or not refresh_token
        or len(refresh_token) > 8192
        or any(char in REFRESH_TOKEN_FORBIDDEN or ord(char) < 0x20 or ord(char) == 0x7F for char in refresh_token)
    ):
        raise AuthStateInvalidError("AUTH_STATE_INVALID: refresh token format is invalid")
    return refresh_token


def refresh_auth_tokens(base_url, refresh_token, *, opener_factory=None):
    """Use the existing cookie-based refresh contract, with redirects disabled."""
    try:
        validate_refresh_token(refresh_token)
    except AuthStateInvalidError:
        raise AuthRefreshError("refresh cookie credential is missing or malformed") from None
    opener_factory = build_opener if opener_factory is None else opener_factory
    opener = opener_factory(ProxyHandler({}), NoRedirectHandler())
    request = Request(
        base_url.rstrip("/") + "/api/v1/auth/refresh",
        data=b"",
        headers={
            "Accept": "application/json",
            "Cookie": f"{REFRESH_COOKIE_NAME}={refresh_token}",
        },
        method="POST",
    )
    try:
        with opener.open(request, timeout=REFRESH_TIMEOUT_SECONDS) as response:
            if response.getcode() != 200:
                raise AuthRefreshError("refresh endpoint returned a non-200 status")
            body = response.read(REFRESH_RESPONSE_LIMIT_BYTES + 1)
            headers = response.headers
            set_cookies = headers.get_all("Set-Cookie") if hasattr(headers, "get_all") else None
            if not set_cookies and hasattr(headers, "get"):
                single = headers.get("Set-Cookie")
                set_cookies = [single] if single else []
    except AuthRefreshError:
        raise
    except (HTTPError, URLError, TimeoutError, OSError) as error:
        raise AuthRefreshError(f"refresh request failed ({type(error).__name__})") from None
    except Exception as error:
        raise AuthRefreshError(f"refresh request failed ({type(error).__name__})") from None

    if len(body) > REFRESH_RESPONSE_LIMIT_BYTES:
        raise AuthRefreshError("refresh response exceeded the allowed size")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise AuthRefreshError("refresh response was not valid JSON") from None
    access_token = payload.get("accessToken") if isinstance(payload, dict) else None
    if not isinstance(access_token, str) or not access_token:
        raise AuthRefreshError("refresh response did not contain accessToken")

    rotated_refresh_token = None
    for header in set_cookies or []:
        parsed = SimpleCookie()
        try:
            parsed.load(header)
        except Exception:
            continue
        morsel = parsed.get(REFRESH_COOKIE_NAME)
        if morsel and morsel.value and morsel["path"] == REFRESH_COOKIE_PATH:
            rotated_refresh_token = morsel.value
            break
    if not rotated_refresh_token:
        raise AuthRefreshError("refresh response did not rotate the refreshToken cookie")
    return access_token, rotated_refresh_token


def validate_credentials(access_token, refresh_token, subject=None):
    if not isinstance(access_token, str) or not access_token or access_token.lower().startswith("bearer "):
        raise AuthStateInvalidError("AUTH_STATE_INVALID: access token is missing or malformed")
    actual_subject, _expiration = decode_jwt_identity(access_token)
    validate_refresh_token(refresh_token)
    if subject is not None and str(subject) != actual_subject:
        raise AuthStateInvalidError("AUTH_STATE_INVALID: stored subject does not match access token")
    return actual_subject


def _check_state_directory(path, *, creating=False):
    parent = path.parent
    if creating:
        try:
            parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        except OSError as error:
            raise AuthStatePersistError(
                f"TOKEN_STATE_PERSIST_FAILED: cannot create private auth-state directory ({type(error).__name__})"
            ) from None
    try:
        info = parent.lstat()
    except OSError as error:
        error_type = type(error).__name__
        error_class = AuthStatePersistError if creating else AuthStateInvalidError
        code = "TOKEN_STATE_PERSIST_FAILED" if creating else "AUTH_STATE_INVALID"
        raise error_class(f"{code}: cannot inspect auth-state directory ({error_type})") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        error_class = AuthStatePersistError if creating else AuthStateInvalidError
        code = "TOKEN_STATE_PERSIST_FAILED" if creating else "AUTH_STATE_INVALID"
        raise error_class(f"{code}: auth-state parent must be a private directory")
    if creating:
        try:
            os.chmod(parent, 0o700)
        except OSError as error:
            raise AuthStatePersistError(
                f"TOKEN_STATE_PERSIST_FAILED: cannot secure auth-state directory ({type(error).__name__})"
            ) from None
        info = parent.lstat()
    if stat.S_IMODE(info.st_mode) != 0o700:
        raise AuthStateInvalidError("AUTH_STATE_INVALID: auth-state directory permissions must be 0700")


def _check_state_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except OSError as error:
        raise AuthStateInvalidError(
            f"AUTH_STATE_INVALID: cannot inspect auth-state file ({type(error).__name__})"
        ) from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise AuthStateInvalidError("AUTH_STATE_INVALID: auth-state path must be a regular file")
    if stat.S_IMODE(info.st_mode) != 0o600:
        raise AuthStateInvalidError("AUTH_STATE_INVALID: auth-state file permissions must be 0600")
    if info.st_size > 32 * 1024:
        raise AuthStateInvalidError("AUTH_STATE_INVALID: auth-state file exceeds the allowed size")
    return True


def load_auth_state(path=None):
    state_path = normalized_auth_state_path(path)
    if state_path.is_symlink():
        raise AuthStateInvalidError("AUTH_STATE_INVALID: auth-state path cannot be a symbolic link")
    if not state_path.exists():
        # lstat catches dangling symlinks and permission errors which exists() hides.
        if _check_state_file(state_path):
            pass
        else:
            return None
    _check_state_directory(state_path)
    if not _check_state_file(state_path):
        return None
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise AuthStateInvalidError(
            f"AUTH_STATE_INVALID: auth-state JSON cannot be read ({type(error).__name__})"
        ) from None
    if (
        not isinstance(payload, dict)
        or isinstance(payload.get("schema_version"), bool)
        or payload.get("schema_version") != SCHEMA_VERSION
    ):
        raise AuthStateInvalidError("AUTH_STATE_INVALID: unsupported auth-state schema")
    access_token = payload.get("access_token")
    refresh_token = payload.get("refresh_token")
    subject = payload.get("subject")
    updated_at = payload.get("updated_at_utc")
    if not isinstance(subject, str) or not subject or not isinstance(updated_at, str):
        raise AuthStateInvalidError("AUTH_STATE_INVALID: required auth-state fields are missing")
    try:
        parsed_updated_at = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    except ValueError:
        raise AuthStateInvalidError("AUTH_STATE_INVALID: updated_at_utc is invalid") from None
    if parsed_updated_at.tzinfo is None or parsed_updated_at.utcoffset().total_seconds() != 0:
        raise AuthStateInvalidError("AUTH_STATE_INVALID: updated_at_utc must be UTC")
    validate_credentials(access_token, refresh_token, subject)
    return {
        "schema_version": SCHEMA_VERSION,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "subject": subject,
        "updated_at_utc": updated_at,
    }


def _secure_existing_target(path):
    if path.is_symlink():
        raise AuthStatePersistError("TOKEN_STATE_PERSIST_FAILED: auth-state path cannot be a symbolic link")
    _check_state_directory(path, creating=True)
    if path.exists() or path.is_symlink():
        try:
            info = path.lstat()
        except OSError as error:
            raise AuthStatePersistError(
                f"TOKEN_STATE_PERSIST_FAILED: cannot inspect existing state ({type(error).__name__})"
            ) from None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise AuthStatePersistError("TOKEN_STATE_PERSIST_FAILED: existing auth state is not a regular file")
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise AuthStatePersistError("TOKEN_STATE_PERSIST_FAILED: existing auth-state file must be 0600")


def persist_auth_state(access_token, refresh_token, subject, path=None, *, replace_fn=None, now=None):
    state_path = normalized_auth_state_path(path)
    actual_subject = validate_credentials(access_token, refresh_token, subject)
    _secure_existing_target(state_path)
    try:
        old_state = load_auth_state(state_path)
        if old_state is not None and old_state["subject"] != actual_subject:
            raise AuthStateInvalidError("AUTH_STATE_INVALID: refusing to change the stored subject")
    except AuthStateInvalidError as error:
        raise AuthStatePersistError(str(error)) from None

    timestamp = now or datetime.now(timezone.utc)
    updated_at = timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    document = {
        "schema_version": SCHEMA_VERSION,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "subject": actual_subject,
        "updated_at_utc": updated_at,
    }
    temp_path = None
    temp_fd = None
    try:
        temp_fd, temp_name = tempfile.mkstemp(
            prefix=f".{state_path.name}.", suffix=".tmp", dir=state_path.parent,
        )
        temp_path = Path(temp_name)
        os.fchmod(temp_fd, 0o600)
        output_file = os.fdopen(temp_fd, "w", encoding="utf-8")
        temp_fd = None  # output_file now owns the descriptor.
        with output_file as output:
            json.dump(document, output, separators=(",", ":"), sort_keys=True)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        (os.replace if replace_fn is None else replace_fn)(temp_path, state_path)
        os.chmod(state_path, 0o600)
        try:
            dir_fd = os.open(state_path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except AuthStateError:
        raise
    except Exception as error:
        raise AuthStatePersistError(
            f"TOKEN_STATE_PERSIST_FAILED: atomic auth-state update failed ({type(error).__name__})"
        ) from None
    finally:
        if temp_fd is not None:
            try:
                os.close(temp_fd)
            except OSError:
                pass
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return document


def resolve_auth_credentials(path=None, *, env_access="", env_refresh="", memory_access=""):
    """Apply campaign-memory > state > env bootstrap precedence; ambient env is never read."""
    state = load_auth_state(path)
    if memory_access:
        memory_subject, _expiration = decode_jwt_identity(memory_access)
        if state is not None:
            if state["subject"] != memory_subject:
                raise AuthStateInvalidError("AUTH_STATE_INVALID: campaign token subject differs from persistent state")
            refresh_token = state["refresh_token"]
        else:
            refresh_token = env_refresh or ""
            if refresh_token:
                validate_refresh_token(refresh_token)
        return {
            "access_token": memory_access,
            "refresh_token": refresh_token,
            "subject": memory_subject,
            "auth_source": "CAMPAIGN_MEMORY",
            "auth_state_updated": False,
        }
    if state is not None:
        return {
            "access_token": state["access_token"],
            "refresh_token": state["refresh_token"],
            "subject": state["subject"],
            "auth_source": "STATE",
            "auth_state_updated": False,
        }
    if not env_access:
        raise AuthStateInvalidError("ACCESS_TOKEN is required in auth state or B1 env file")
    subject, _expiration = decode_jwt_identity(env_access)
    if env_refresh:
        validate_refresh_token(env_refresh)
        persist_auth_state(env_access, env_refresh, subject, path)
        return {
            "access_token": env_access,
            "refresh_token": env_refresh,
            "subject": subject,
            "auth_source": "ENV_BOOTSTRAP",
            "auth_state_updated": True,
        }
    return {
        "access_token": env_access,
        "refresh_token": "",
        "subject": subject,
        "auth_source": "ENV_BOOTSTRAP",
        "auth_state_updated": False,
    }


def ensure_fresh_access_token(
    base_url, state_path, required_seconds, *, env_access="", env_refresh="",
    now=None, refresh_fn=None,
):
    """Return (access_token, auth_source, refreshed) valid for at least required_seconds.

    Loads state (or bootstraps it from env tokens), refreshes through the cookie
    contract when the TTL is short, requires the same JWT subject afterwards and
    persists the rotated pair atomically. Never returns or logs token contents
    anywhere else.
    """
    import time

    refresh_fn = refresh_auth_tokens if refresh_fn is None else refresh_fn
    current = time.time() if now is None else now
    auth = resolve_auth_credentials(state_path, env_access=env_access, env_refresh=env_refresh)
    _subject, expiration = decode_jwt_identity(auth["access_token"])
    if expiration - current > required_seconds:
        return auth["access_token"], auth["auth_source"], False
    refresh_token = auth.get("refresh_token", "")
    if not refresh_token:
        raise AuthStateError("AUTH_STATE_INVALID: access token TTL is too short and no refresh token is stored")
    try:
        new_access, new_refresh = refresh_fn(base_url, refresh_token)
    except AuthRefreshError as error:
        raise AuthStateError(f"TOKEN_REFRESH_FAILED: {error}") from None
    subject = validate_credentials(new_access, new_refresh, auth["subject"])
    _new_subject, new_expiration = decode_jwt_identity(new_access)
    persist_auth_state(new_access, new_refresh, subject, state_path)
    if new_expiration - current <= required_seconds:
        raise AuthStateError("TOKEN_TTL_INSUFFICIENT: refreshed access token still expires before the run ends")
    return new_access, "REFRESHED_STATE", True
