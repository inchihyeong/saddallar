"""Real Agent ChatOpenAI contract tests against only the local LLM mock."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[5]
AGENT_ROOT = REPO_ROOT / "AI" / "agent-server"
MOCK_APP = Path(__file__).resolve().parents[1] / "app.py"
sys.path.insert(0, str(AGENT_ROOT))

mock_spec = importlib.util.spec_from_file_location("sre_llm_mock_app", MOCK_APP)
mock_app = importlib.util.module_from_spec(mock_spec)
assert mock_spec.loader is not None
mock_spec.loader.exec_module(mock_app)

HAS_AGENT_CLIENT = importlib.util.find_spec("langchain_openai") is not None


@unittest.skipUnless(HAS_AGENT_CLIENT, "run with the existing AI/agent-server environment")
class AgentContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_router_and_stock_intent_use_chat_completions_json_schema(self):
        from langchain_openai import ChatOpenAI
        from langchain_core.messages import HumanMessage

        from app.clients.gms import openai_base_url
        from app.clients.llm import get_llm
        from app.config import get_settings
        from app.graph.nodes.router import RouteDecision, route_node
        from app.graph.nodes.stock_identification import stock_analysis_intent_node
        from app.graph.state import StockAnalysisIntent

        requests = []
        server = mock_app.create_server(request_observer=requests.append)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        gms_base_url = f"http://{host}:{port}"
        variables = {
            "GMS_BASE_URL": gms_base_url,
            "GMS_API_KEY": "mock-key",
            "LLM_MODEL_UTILITY": "mock-small",
        }
        try:
            with patch.dict(os.environ, variables, clear=False):
                get_settings.cache_clear()
                get_llm.cache_clear()
                self.assertEqual(openai_base_url(gms_base_url), f"{gms_base_url}/api.openai.com/v1")
                settings = get_settings()
                self.assertEqual("mock-key", settings.gms_api_key)

                llm = get_llm(settings.llm_model_utility)
                self.assertIsInstance(llm, ChatOpenAI)
                self.assertIsNotNone(llm.with_structured_output(RouteDecision))
                route = await route_node({
                    "messages": [HumanMessage(content="삼성전자 현재가 알려줘")],
                })
                self.assertEqual({"route": "stock_analysis"}, route)

                name_intent = await stock_analysis_intent_node({
                    "messages": [HumanMessage(content="삼성전자 현재가 알려줘")],
                })
                self.assertEqual(StockAnalysisIntent(
                    origin_utterance="삼성전자 현재가 알려줘",
                    stock="삼성전자",
                    aspects=("QUOTE_PRICE",),
                ), name_intent["stock_analysis_intent"])
                self.assertEqual("SEARCH_REQUIRED", name_intent["stock_identification_status"])

                code_intent = await stock_analysis_intent_node({
                    "messages": [HumanMessage(content="005930 현재가 알려줘")],
                })
                self.assertEqual(StockAnalysisIntent(
                    origin_utterance="005930 현재가 알려줘",
                    symbol="005930",
                    aspects=("QUOTE_PRICE",),
                ), code_intent["stock_analysis_intent"])
                self.assertEqual("RESOLVED", code_intent["stock_identification_status"])

                schema_requests = [
                    request for request in requests
                    if isinstance(request.get("response_format"), dict)
                    and request["response_format"].get("type") == "json_schema"
                ]
                self.assertEqual(
                    ["RouteDecision", "StockAnalysisIntent", "StockAnalysisIntent"],
                    [request["response_format"]["json_schema"]["name"] for request in schema_requests],
                )
                self.assertTrue(all("tools" not in request for request in schema_requests))
        finally:
            get_llm.cache_clear()
            get_settings.cache_clear()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
