import http.client
import importlib.util
import io
import json
import logging
from pathlib import Path
import sys
import threading
import time
import unittest

MOCK_APP = Path(__file__).resolve().parents[1] / "app.py"
mock_spec = importlib.util.spec_from_file_location("sre_llm_mock_for_unit_tests", MOCK_APP)
mock_app = importlib.util.module_from_spec(mock_spec)
assert mock_spec.loader is not None
mock_spec.loader.exec_module(mock_app)
CHAT_COMPLETIONS_PATH = mock_app.CHAT_COMPLETIONS_PATH
create_server = mock_app.create_server


class MockServerTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.server = create_server(request_observer=self.requests.append)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=3)
        encoded = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        connection.request(method, path, body=encoded, headers=headers or {})
        response = connection.getresponse()
        payload = response.read()
        content_type = response.getheader("Content-Type", "")
        connection.close()
        decoded = payload.decode("utf-8")
        return response.status, content_type, decoded

    def test_health_endpoint(self):
        status, content_type, body = self.request("GET", "/health")
        self.assertEqual(200, status)
        self.assertIn("application/json", content_type)
        self.assertEqual({"status": "ok"}, json.loads(body))

    def test_general_chat_completion_contract(self):
        status, content_type, body = self.request(
            "POST",
            CHAT_COMPLETIONS_PATH,
            {"model": "gpt-test", "messages": [{"role": "user", "content": "hello"}]},
            {"Authorization": "Bearer never-logged-test-key"},
        )
        self.assertEqual(200, status)
        self.assertIn("application/json", content_type)
        response = json.loads(body)
        self.assertEqual("chat.completion", response["object"])
        self.assertEqual("gpt-test", response["model"])
        self.assertEqual("assistant", response["choices"][0]["message"]["role"])
        self.assertEqual("llm-mock deterministic response", response["choices"][0]["message"]["content"])
        self.assertEqual({"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}, response["usage"])

    def test_logs_are_json_and_never_include_prompt_or_authorization(self):
        secret = "synthetic-private-auth-value"
        prompt = "synthetic-private-prompt-value"
        stream = io.StringIO()
        logger = logging.getLogger("llm_mock")
        old_level = logger.level
        handler = logging.StreamHandler(stream)
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
        try:
            status, _content_type, _body = self.request(
                "POST", CHAT_COMPLETIONS_PATH,
                {"model": "gpt-test", "messages": [{"role": "user", "content": prompt}]},
                {"Authorization": f"Bearer {secret}"},
            )
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
        self.assertEqual(200, status)
        lines = stream.getvalue().splitlines()
        self.assertEqual(1, len(lines))
        self.assertEqual("chat_completion", json.loads(lines[0])["schema_or_scenario"])
        self.assertNotIn(prompt, stream.getvalue())
        self.assertNotIn(secret, stream.getvalue())

    def test_kustomize_app_copy_matches_canonical_mock_source(self):
        mock_root = Path(__file__).resolve().parents[1]
        repo_root = Path(__file__).resolve().parents[5]
        canonical = mock_root / "app.py"
        configmap_source = repo_root / "k3s" / "test-support" / "llm-mock" / "app.py"
        self.assertEqual(canonical.read_bytes(), configmap_source.read_bytes())

    def test_structured_fixtures_use_schema_names_and_user_keywords(self):
        for utterance, expected in (
            (
                "삼성전자 현재가 알려줘",
                {"origin_utterance": "삼성전자 현재가 알려줘", "stock": "삼성전자", "symbol": None,
                 "aspects": ["QUOTE_PRICE"], "period": None},
            ),
            (
                "005930 현재가 알려줘",
                {"origin_utterance": "005930 현재가 알려줘", "stock": None, "symbol": "005930",
                 "aspects": ["QUOTE_PRICE"], "period": None},
            ),
        ):
            with self.subTest(utterance=utterance):
                status, _content_type, body = self.request(
                    "POST", CHAT_COMPLETIONS_PATH,
                    {
                        "model": "gpt-test",
                        "messages": [{"role": "user", "content": utterance}],
                        "response_format": {
                            "type": "json_schema",
                            "json_schema": {"name": "StockAnalysisIntent", "schema": {}},
                        },
                    },
                )
                self.assertEqual(200, status)
                response = json.loads(body)
                self.assertEqual(expected, json.loads(response["choices"][0]["message"]["content"]))

    def test_tool_in_request_gets_plain_response_without_tool_calls(self):
        status, _content_type, body = self.request(
            "POST",
            CHAT_COMPLETIONS_PATH,
            {
                "model": "gpt-test",
                "messages": [{"role": "user", "content": "lookup"}],
                "tools": [{"type": "function", "function": {"name": "lookup", "parameters": {}}}],
            },
        )
        self.assertEqual(200, status)
        message = json.loads(body)["choices"][0]["message"]
        self.assertNotIn("tool_calls", message)
        self.assertEqual("assistant", message["role"])

    def test_unsupported_schema_returns_400_and_server_stays_healthy(self):
        status, _content_type, body = self.request(
            "POST",
            CHAT_COMPLETIONS_PATH,
            {
                "model": "gpt-test",
                "messages": [{"role": "user", "content": "private prompt must not be logged"}],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "UnsupportedIntent", "schema": {}},
                },
            },
        )
        self.assertEqual(400, status)
        self.assertEqual(
            {"error": {"message": "llm-mock: unsupported request", "type": "invalid_request_error"}},
            json.loads(body),
        )
        health_status, _content_type, health_body = self.request("GET", "/health")
        self.assertEqual(200, health_status)
        self.assertEqual({"status": "ok"}, json.loads(health_body))

    def test_delay_applies_only_to_chat_completions(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.server = create_server(delay_ms=300, request_observer=self.requests.append)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address

        started = time.perf_counter()
        status, _content_type, _body = self.request("GET", "/health")
        self.assertEqual(200, status)
        self.assertLess((time.perf_counter() - started) * 1000, 150)

        started = time.perf_counter()
        status, _content_type, _body = self.request("GET", "/nope")
        self.assertEqual(404, status)
        self.assertLess((time.perf_counter() - started) * 1000, 150)

        started = time.perf_counter()
        status, _content_type, _body = self.request("POST", CHAT_COMPLETIONS_PATH, {
            "model": "m", "messages": [{"role": "user", "content": "hi"}],
        })
        self.assertEqual(200, status)
        self.assertGreaterEqual((time.perf_counter() - started) * 1000, 300)

        metrics_status, content_type, metrics = self.request("GET", "/metrics")
        self.assertEqual(200, metrics_status)
        self.assertIn("text/plain", content_type)
        self.assertIn("llm_mock_requests_total", metrics)

    def test_other_paths_and_methods_return_json_404(self):
        for method, path in (("GET", "/unknown"), ("POST", "/responses"), ("PUT", "/health")):
            with self.subTest(method=method, path=path):
                status, content_type, body = self.request(method, path)
                self.assertEqual(404, status)
                self.assertIn("application/json", content_type)
                self.assertIn("error", json.loads(body))


if __name__ == "__main__":
    unittest.main()
