#!/usr/bin/env python3
"""Deterministic stdlib-only OpenAI Chat Completions mock for isolated SRE tests."""

from __future__ import annotations

from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
import re
import threading
import time
from typing import Any, Callable


CHAT_COMPLETIONS_PATH = "/api.openai.com/v1/chat/completions"
HEALTH_PATH = "/health"
METRICS_PATH = "/metrics"
MAX_REQUEST_BYTES = 4 * 1024 * 1024
SUPPORTED_SCHEMAS = {"RouteDecision", "StockAnalysisIntent"}
LOGGER = logging.getLogger("llm_mock")


def _safe_int_env(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


class MockState:
    def __init__(
        self,
        *,
        delay_ms: int = 0,
        request_observer: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if delay_ms < 0:
            raise ValueError("delay_ms must be non-negative")
        self.delay_ms = delay_ms
        # Observer is only used by contract tests. Production never stores request bodies.
        self.request_observer = request_observer
        self._counts: Counter[tuple[str, int]] = Counter()
        self._lock = threading.Lock()

    def record(self, endpoint: str, status: int) -> None:
        with self._lock:
            self._counts[(endpoint, status)] += 1

    def metrics_text(self) -> str:
        with self._lock:
            rows = sorted(self._counts.items())
        lines = [
            "# HELP llm_mock_requests_total Total requests handled by the LLM mock.",
            "# TYPE llm_mock_requests_total counter",
        ]
        for (endpoint, status), count in rows:
            lines.append(
                f'llm_mock_requests_total{{endpoint="{endpoint}",status="{status}"}} {count}'
            )
        return "\n".join(lines) + "\n"


def _user_text(payload: dict[str, Any]) -> str:
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            text_parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ]
            return " ".join(text_parts)
    return ""


def _fixture_for(schema_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    if schema_name == "RouteDecision":
        return {"route": "stock_analysis"}
    if schema_name == "StockAnalysisIntent":
        utterance = _user_text(payload)
        symbol_match = re.search(r"(?<!\d)(\d{6})(?!\d)", utterance)
        if symbol_match:
            stock = None
            symbol = symbol_match.group(1)
        elif "삼성전자" in utterance:
            stock = "삼성전자"
            symbol = None
        else:
            stock = None
            symbol = None

        if any(word in utterance for word in ("현재가", "주가", "가격", "시세", "얼마")):
            aspects = ["QUOTE_PRICE"]
        elif any(word in utterance for word in ("추세", "흐름")):
            aspects = ["TREND"]
        elif "의견" in utterance or "목표주가" in utterance:
            aspects = ["OPINION"]
        elif "기본정보" in utterance:
            aspects = ["QUOTE_BASIC"]
        else:
            aspects = []
        return {
            "origin_utterance": utterance or "종목 분석 요청",
            "stock": stock,
            "symbol": symbol,
            "aspects": aspects,
            "period": None,
        }
    raise ValueError("unsupported schema")


def _schema_request(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    response_format = payload.get("response_format")
    if response_format is not None:
        if not isinstance(response_format, dict) or response_format.get("type") != "json_schema":
            return None, "unsupported_response_format"
        json_schema = response_format.get("json_schema")
        name = json_schema.get("name") if isinstance(json_schema, dict) else None
        return (name, "json_schema") if isinstance(name, str) else (None, "unsupported_response_format")
    tools = payload.get("tools")
    return None, "tool_request" if tools else "chat_completion"


class MockRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "llm-mock"
    sys_version = ""
    state: MockState

    def log_message(self, _format: str, *_args: Any) -> None:
        # BaseHTTPRequestHandler's default log includes the raw request target.
        return

    def send_error(self, _code: int, _message: str | None = None, _explanation: str | None = None) -> None:
        self._send_json(404, self._error("llm-mock: unsupported request"), endpoint="unmatched")

    @staticmethod
    def _error(message: str) -> dict[str, Any]:
        return {"error": {"message": message, "type": "invalid_request_error"}}

    def _log_access(
        self,
        *,
        endpoint: str,
        model: str | None,
        scenario: str,
        status: int,
        started_at: float,
    ) -> None:
        self.state.record(endpoint, status)
        safe_model = model if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", model) else None
        LOGGER.info(json.dumps({
            "endpoint": endpoint,
            "model": safe_model,
            "schema_or_scenario": scenario,
            "status": status,
            "latency_ms": round((time.perf_counter() - started_at) * 1000, 3),
        }, separators=(",", ":"), ensure_ascii=False))

    def _send_json(
        self,
        status: int,
        body: dict[str, Any],
        *,
        endpoint: str,
        model: str | None = None,
        scenario: str = "unsupported",
        started_at: float | None = None,
    ) -> None:
        started_at = time.perf_counter() if started_at is None else started_at
        encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(encoded)
        self._log_access(
            endpoint=endpoint,
            model=model,
            scenario=scenario,
            status=status,
            started_at=started_at,
        )

    def _delay(self) -> None:
        if self.state.delay_ms:
            time.sleep(self.state.delay_ms / 1000)

    def _not_found(self) -> None:
        started_at = time.perf_counter()
        self._send_json(
            404,
            self._error("llm-mock: unsupported request"),
            endpoint="unmatched",
            started_at=started_at,
        )

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        # /health and /metrics are never delayed: probes have a 2 s timeout and a
        # delayed health check would keep a rolled-out Pod from ever becoming Ready.
        started_at = time.perf_counter()
        if self.path == HEALTH_PATH:
            self._send_json(
                200, {"status": "ok"}, endpoint=HEALTH_PATH,
                scenario="health", started_at=started_at,
            )
            return
        if self.path == METRICS_PATH:
            body = self.state.metrics_text().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self._log_access(
                endpoint=METRICS_PATH, model=None, scenario="metrics", status=200,
                started_at=started_at,
            )
            return
        self._send_json(
            404, self._error("llm-mock: unsupported request"),
            endpoint="unmatched", started_at=started_at,
        )

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path != CHAT_COMPLETIONS_PATH:
            self._not_found()
            return
        started_at = time.perf_counter()
        self._delay()
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            content_length = -1
        if not 0 < content_length <= MAX_REQUEST_BYTES:
            self._send_json(
                400, self._error("llm-mock: invalid request body"),
                endpoint=CHAT_COMPLETIONS_PATH, scenario="invalid_request", started_at=started_at,
            )
            return
        try:
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(
                400, self._error("llm-mock: invalid request body"),
                endpoint=CHAT_COMPLETIONS_PATH, scenario="invalid_request", started_at=started_at,
            )
            return
        if not isinstance(payload, dict):
            self._send_json(
                400, self._error("llm-mock: invalid request body"),
                endpoint=CHAT_COMPLETIONS_PATH, scenario="invalid_request", started_at=started_at,
            )
            return
        if self.state.request_observer is not None:
            self.state.request_observer(payload)

        model = payload.get("model")
        schema_name, scenario = _schema_request(payload)
        if scenario == "unsupported_response_format" or (
            schema_name is not None and schema_name not in SUPPORTED_SCHEMAS
        ):
            self._send_json(
                400, self._error("llm-mock: unsupported request"),
                endpoint=CHAT_COMPLETIONS_PATH, model=model,
                scenario=str(schema_name or scenario), started_at=started_at,
            )
            return

        fixture = _fixture_for(schema_name, payload) if schema_name else None
        content = json.dumps(fixture, ensure_ascii=False, separators=(",", ":")) if fixture else (
            "llm-mock deterministic response"
        )
        message = {"role": "assistant", "content": content}
        response = {
            "id": "chatcmpl-llm-mock",
            "object": "chat.completion",
            "created": 1,
            "model": model if isinstance(model, str) else "llm-mock",
            "choices": [{
                "index": 0,
                "message": message,
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        self._send_json(
            200, response, endpoint=CHAT_COMPLETIONS_PATH,
            model=model if isinstance(model, str) else None,
            scenario=str(schema_name or scenario), started_at=started_at,
        )

    def do_HEAD(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._not_found()

    def do_PUT(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._not_found()

    def do_PATCH(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._not_found()

    def do_DELETE(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._not_found()

    def do_OPTIONS(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._not_found()


class LLMHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_server(
    host: str = "127.0.0.1",
    port: int = 0,
    *,
    delay_ms: int = 0,
    request_observer: Callable[[dict[str, Any]], None] | None = None,
) -> LLMHTTPServer:
    state = MockState(delay_ms=delay_ms, request_observer=request_observer)
    handler_type = type("ConfiguredMockRequestHandler", (MockRequestHandler,), {"state": state})
    server = LLMHTTPServer((host, port), handler_type)
    server.mock_state = state  # type: ignore[attr-defined]
    return server


def main() -> int:
    port = _safe_int_env("LLM_MOCK_PORT", 8000, minimum=1, maximum=65535)
    delay_ms = _safe_int_env("LLM_MOCK_DELAY_MS", 0, minimum=0, maximum=120_000)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    server = create_server("0.0.0.0", port, delay_ms=delay_ms)
    LOGGER.info(json.dumps({
        "event": "server_started", "port": port, "delay_ms": delay_ms,
    }, separators=(",", ":")))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
