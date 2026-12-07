"""GMS Responses API 및 웹 검색 클라이언트 테스트."""

from typing import Any

import pytest

from app.clients.gms import openai_base_url, openai_model
from app.clients.gms_responses import (
    GMSResponsesClient,
    GMSResponsesError,
    WebSearchOptions,
)
from app.config import Settings


class FakeResponsesAPI:
    def __init__(self, response: dict[str, Any] | None = None, error: Exception | None = None):
        self.response = response
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


def settings() -> Settings:
    return Settings(
        _env_file=None,
        gms_base_url="https://gms.ssafy.io/gmsapi/",
        gms_api_key="test-key",
        llm_model_agent="5.4-mini",
    )


def completed_response() -> dict[str, Any]:
    return {
        "id": "resp_test",
        "model": "gpt-5.4-mini-2026-03-17",
        "status": "completed",
        "output": [
            {
                "type": "web_search_call",
                "action": {
                    "sources": [
                        {
                            "title": "삼성전자 최신 뉴스",
                            "url": "https://news.example/articles/1",
                        }
                    ]
                },
            },
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": "삼성전자 관련 최신 뉴스입니다.",
                        "annotations": [
                            {
                                "type": "url_citation",
                                "title": "삼성전자 최신 뉴스",
                                "url": "https://news.example/articles/1",
                            },
                            {
                                "type": "url_citation",
                                "title": "추가 출처",
                                "url": "https://news.example/articles/2",
                            },
                        ],
                    }
                ],
            },
        ],
        "usage": {"input_tokens": 400, "output_tokens": 100, "total_tokens": 500},
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            "https://gms.ssafy.io/gmsapi/",
            "https://gms.ssafy.io/gmsapi/api.openai.com/v1",
        ),
        (
            "https://gms.ssafy.io/gmsapi/api.openai.com/v1/",
            "https://gms.ssafy.io/gmsapi/api.openai.com/v1",
        ),
    ],
)
def test_openai_base_url_adds_gms_target_path_once(value: str, expected: str) -> None:
    assert openai_base_url(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("5.4-mini", "gpt-5.4-mini"), ("gpt-5.4-mini", "gpt-5.4-mini")],
)
def test_openai_model_adds_prefix_once(value: str, expected: str) -> None:
    assert openai_model(value) == expected


async def test_web_search_calls_responses_api_with_bounded_options() -> None:
    api = FakeResponsesAPI(completed_response())
    client = GMSResponsesClient(settings(), responses_api=api)

    result = await client.web_search(" 삼성전자 최신 뉴스 ")

    assert api.calls == [
        {
            "model": "gpt-5.4-mini",
            "input": "삼성전자 최신 뉴스",
            "tools": [{"type": "web_search", "search_context_size": "low"}],
            "tool_choice": "auto",
            "include": ["web_search_call.action.sources"],
            "max_tool_calls": 3,
            "max_output_tokens": 1200,
            "store": False,
        }
    ]
    assert result.response_id == "resp_test"
    assert result.text == "삼성전자 관련 최신 뉴스입니다."
    assert result.search_call_count == 1
    assert [source.url for source in result.sources] == [
        "https://news.example/articles/1",
        "https://news.example/articles/2",
    ]
    assert result.usage.total_tokens == 500


async def test_web_search_applies_explicit_cost_limits() -> None:
    api = FakeResponsesAPI(completed_response())
    client = GMSResponsesClient(settings(), responses_api=api)

    await client.web_search(
        "반도체 뉴스",
        options=WebSearchOptions(
            search_context_size="medium",
            max_tool_calls=1,
            max_output_tokens=300,
        ),
    )

    assert api.calls[0]["tools"][0]["search_context_size"] == "medium"
    assert api.calls[0]["max_tool_calls"] == 1
    assert api.calls[0]["max_output_tokens"] == 300


@pytest.mark.parametrize(
    "options",
    [
        WebSearchOptions,
        lambda: WebSearchOptions(max_tool_calls=0),
        lambda: WebSearchOptions(max_output_tokens=0),
    ],
)
def test_web_search_options_reject_invalid_limits(options: Any) -> None:
    if options is WebSearchOptions:
        assert options().max_tool_calls == 3
        return
    with pytest.raises(ValueError):
        options()


async def test_web_search_rejects_empty_query_before_api_call() -> None:
    api = FakeResponsesAPI(completed_response())
    client = GMSResponsesClient(settings(), responses_api=api)

    with pytest.raises(ValueError, match="query"):
        await client.web_search("   ")

    assert api.calls == []


async def test_web_search_wraps_gateway_failure_without_exposing_details() -> None:
    api = FakeResponsesAPI(error=RuntimeError("secret upstream detail"))
    client = GMSResponsesClient(settings(), responses_api=api)

    with pytest.raises(GMSResponsesError, match="호출에 실패") as exc_info:
        await client.web_search("삼성전자 뉴스")

    assert "secret upstream detail" not in str(exc_info.value)


@pytest.mark.parametrize(
    "response",
    [
        {**completed_response(), "status": "incomplete"},
        {**completed_response(), "output": []},
    ],
)
async def test_web_search_rejects_incomplete_or_empty_response(response: dict[str, Any]) -> None:
    api = FakeResponsesAPI(response)
    client = GMSResponsesClient(settings(), responses_api=api)

    with pytest.raises(GMSResponsesError):
        await client.web_search("삼성전자 뉴스")
