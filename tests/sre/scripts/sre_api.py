"""Authenticated, redirect-free Backend API calls shared by SRE tools."""

import json
import math
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from sre_safety import SreInputError, required_env, validate_base_url


class ApiError(RuntimeError):
    """Backend API request failed without exposing response contents."""


class NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def positive_timeout_env(name, fallback):
    raw = os.environ.get(name, str(fallback)).strip()
    try:
        value = float(raw)
    except ValueError as error:
        raise SreInputError(f"{name} must be a positive number of seconds") from error
    if not math.isfinite(value) or value <= 0:
        raise SreInputError(f"{name} must be a positive number of seconds")
    return value


class BackendApi:
    def __init__(self, *, timeout_seconds=None, timeout_env="SRE_SEED_HTTP_TIMEOUT", access_token=None):
        raw_base_url = required_env("BASE_URL")
        self.base_url = validate_base_url(raw_base_url)
        # Callers with a persistent auth state pass the token; others read ACCESS_TOKEN.
        self.access_token = access_token or required_env("ACCESS_TOKEN")
        if self.access_token.lower().startswith("bearer "):
            raise SreInputError("ACCESS_TOKEN must be the raw token without the Bearer prefix")
        self.expected_email = required_env("SRE_TEST_USER_EMAIL").casefold()
        self.timeout = timeout_seconds or positive_timeout_env(timeout_env, 10)
        self.opener = build_opener(NoRedirectHandler())

    def request(self, method, path, expected_status, payload=None):
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        }
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        request = Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                status = response.getcode()
                response_body = response.read()
                response_headers = response.headers
        except HTTPError as error:
            raise ApiError(f"{method} {path} returned HTTP {error.code}") from None
        except URLError:
            raise ApiError(f"{method} {path} failed to reach the configured Backend") from None

        if status != expected_status:
            raise ApiError(f"{method} {path} returned HTTP {status}, expected {expected_status}")
        if not response_body:
            return None, response_headers
        try:
            return json.loads(response_body.decode("utf-8")), response_headers
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(f"{method} {path} returned invalid JSON") from None

    @staticmethod
    def unwrap_data(payload, path):
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise ApiError(f"{path} did not return a successful API response")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ApiError(f"{path} returned an unexpected response shape")
        return data

    def verify_test_user(self):
        payload, _ = self.request("GET", "/api/v1/users/me", 200)
        profile = self.unwrap_data(payload, "/api/v1/users/me")
        email = profile.get("email")
        if not isinstance(email, str) or email.casefold() != self.expected_email:
            raise ApiError("The authenticated user does not match SRE_TEST_USER_EMAIL")

    def list_all_chats(self):
        chats = []
        cursor = None
        seen_cursors = set()
        while True:
            query = {"size": 50}
            if cursor is not None:
                query["cursor"] = cursor
            path = "/api/v1/chats?" + urlencode(query)
            payload, _ = self.request("GET", path, 200)
            page = self.unwrap_data(payload, "/api/v1/chats")
            page_chats = page.get("chats")
            has_next = page.get("hasNext")
            if not isinstance(page_chats, list) or not isinstance(has_next, bool):
                raise ApiError("GET /api/v1/chats returned an unexpected page shape")
            for chat in page_chats:
                if (
                    not isinstance(chat, dict)
                    or not isinstance(chat.get("chatId"), int)
                    or isinstance(chat.get("chatId"), bool)
                    or not isinstance(chat.get("chatTitle"), str)
                ):
                    raise ApiError("GET /api/v1/chats returned an invalid chat entry")
                chats.append(chat)
            if not has_next:
                return chats
            next_cursor = page.get("nextCursor")
            if (
                not isinstance(next_cursor, int)
                or isinstance(next_cursor, bool)
                or next_cursor <= 0
                or next_cursor in seen_cursors
            ):
                raise ApiError("GET /api/v1/chats returned an invalid pagination cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    def list_messages(self, chat_id):
        path = f"/api/v1/chats/{chat_id}/messages?size=50"
        payload, _ = self.request("GET", path, 200)
        page = self.unwrap_data(payload, path)
        messages = page.get("messages")
        if not isinstance(messages, list) or not isinstance(page.get("hasNext"), bool):
            raise ApiError(f"{path} returned an unexpected response shape")
        return page

    def create_chat(self, title):
        payload, _ = self.request("POST", "/api/v1/chats", 201, {"message": title})
        chat = self.unwrap_data(payload, "/api/v1/chats")
        if chat.get("chatTitle") != title or not isinstance(chat.get("chatId"), int):
            raise ApiError(f"Chat creation returned an unexpected response for {title}")
        return chat

    def soft_delete_chat(self, chat_id):
        self.request("DELETE", f"/api/v1/chats/{chat_id}", 204)
