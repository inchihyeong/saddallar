# SRE LLM Mock

This is a deterministic, stdlib-only OpenAI Chat Completions endpoint for SRE tests. It keeps the Agent's existing `ChatOpenAI` and `AsyncOpenAI` clients on their normal HTTP path while replacing only the GMS base URL. It makes no outbound network calls and does not validate or log Authorization values.

## Local run

From the repository root:

```bash
LLM_MOCK_PORT=8000 LLM_MOCK_DELAY_MS=0 python3 tests/sre/mocks/llm-mock/app.py
```

`LLM_MOCK_PORT` defaults to `8000`; `LLM_MOCK_DELAY_MS` defaults to `0` and adds a fixed delay to each request, including health probes. The mock listens on all interfaces when run as a process. Do not expose it outside an isolated test network.

Supported endpoints:

- `GET /health` returns `{"status":"ok"}`.
- `GET /metrics` returns request counters in Prometheus text format.
- `POST /api.openai.com/v1/chat/completions` returns deterministic Chat Completions responses for `RouteDecision` and `StockAnalysisIntent` JSON-schema requests. Other ordinary chat and tool-in-request calls receive a plain assistant response without `tool_calls`.
- Unsupported schemas, paths, and methods receive JSON errors. `/responses` is not implemented.

The P0 fixtures route to `stock_analysis`; a stock-intent request for Samsung current price returns `QUOTE_PRICE`, using `삼성전자` as the stock name or an explicitly supplied six-digit symbol. The server returns the request's model value. Its one-line INFO JSON logs contain only endpoint, model, schema/scenario, status, and latency; request prompts and credentials are excluded.

## Mock tests

Run the stdlib tests without Agent dependencies:

```bash
cd tests/sre/mocks/llm-mock
python3 -m unittest discover -s tests -p 'test_llm_mock.py' -v
```

The actual Agent client contract test belongs to the locked Agent environment. From the repository root, use the existing environment without syncing or installing dependencies:

```bash
cd AI/agent-server
.venv/bin/python -m pytest ../../tests/sre/mocks/llm-mock/tests/test_agent_contract.py -q
```

If the project environment is managed through an already-installed `uv`, the equivalent is `uv run --locked pytest ../../tests/sre/mocks/llm-mock/tests/test_agent_contract.py -q`. The contract test starts a loopback server on an ephemeral port, sets `GMS_BASE_URL` to that server and `GMS_API_KEY=mock-key`, then calls the real `route_node` and `stock_analysis_intent_node` through `get_llm()` and `openai_base_url()`.

The Kubernetes ConfigMap directory carries a byte-for-byte copy of `app.py` because default Kustomize load restrictions reject generator files outside the kustomization directory. A local test detects copy drift.

## Limitations

This is not a general LLM simulator. P0 only covers the router and stock-intent schemas. Portfolio, order, insight, narrative generation, and Responses API web search are not implemented. MCP/KIS behavior is not mocked here. A Samsung name request reaches the Agent's deterministic stock-search node, which still requires the separately configured MCP environment for a full graph run.
