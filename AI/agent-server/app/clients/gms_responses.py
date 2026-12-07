"""GMS를 통한 OpenAI Responses API 및 웹 검색 클라이언트."""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal, Protocol, cast

from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field

from app.clients.gms import openai_base_url, openai_model
from app.config import Settings, get_settings, require_gms_credentials

SearchContextSize = Literal["low", "medium", "high"]


class GMSResponsesError(RuntimeError):
    """GMS Responses API 호출 또는 응답 계약 오류."""


class WebSource(BaseModel):
    """웹 검색 결과가 인용하거나 조회한 출처."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = None
    url: str = Field(min_length=1)


class TokenUsage(BaseModel):
    """Responses API가 보고한 토큰 사용량."""

    model_config = ConfigDict(extra="forbid")

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class WebSearchResult(BaseModel):
    """뉴스 노드가 OpenAI SDK 세부 타입 없이 사용하는 웹 검색 결과."""

    model_config = ConfigDict(extra="forbid")

    response_id: str = Field(min_length=1)
    model: str = Field(min_length=1)
    text: str = Field(min_length=1)
    sources: tuple[WebSource, ...] = ()
    search_call_count: int = Field(ge=1)
    usage: TokenUsage = Field(default_factory=TokenUsage)


@dataclass(frozen=True)
class WebSearchOptions:
    """한 번의 웹 검색 호출에 적용할 비용 및 탐색 상한."""

    search_context_size: SearchContextSize = "low"
    max_tool_calls: int = 3
    max_output_tokens: int = 1_200

    def __post_init__(self) -> None:
        if self.max_tool_calls < 1:
            raise ValueError("max_tool_calls는 1 이상이어야 합니다.")
        if self.max_output_tokens < 1:
            raise ValueError("max_output_tokens는 1 이상이어야 합니다.")


class ResponsesAPI(Protocol):
    async def create(self, **kwargs: Any) -> Any: ...


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        if isinstance(dumped, Mapping):
            return dict(dumped)
    raise GMSResponsesError("GMS Responses API 응답 형식을 해석할 수 없습니다.")


def _append_source(
    sources: list[WebSource],
    seen_urls: set[str],
    raw_source: Mapping[str, Any],
) -> None:
    url = raw_source.get("url")
    if not isinstance(url, str) or not url.strip() or url in seen_urls:
        return
    title = raw_source.get("title")
    sources.append(
        WebSource(
            title=title if isinstance(title, str) and title.strip() else None,
            url=url,
        )
    )
    seen_urls.add(url)


def _parse_web_search_response(response: Any) -> WebSearchResult:
    data = _as_dict(response)
    if data.get("status") != "completed":
        raise GMSResponsesError("GMS 웹 검색이 완료되지 않았습니다.")
    response_id = data.get("id")
    model = data.get("model")
    if not isinstance(response_id, str) or not isinstance(model, str):
        raise GMSResponsesError("GMS 웹 검색 응답의 식별 정보가 누락되었습니다.")

    texts: list[str] = []
    sources: list[WebSource] = []
    seen_urls: set[str] = set()
    search_call_count = 0

    for output in data.get("output") or ():
        if not isinstance(output, Mapping):
            continue
        output_type = output.get("type")
        if output_type == "web_search_call":
            search_call_count += 1
            action = output.get("action")
            if isinstance(action, Mapping):
                for source in action.get("sources") or ():
                    if isinstance(source, Mapping):
                        _append_source(sources, seen_urls, source)
        elif output_type == "message":
            for content in output.get("content") or ():
                if not isinstance(content, Mapping) or content.get("type") != "output_text":
                    continue
                text = content.get("text")
                if isinstance(text, str) and text.strip():
                    texts.append(text.strip())
                for annotation in content.get("annotations") or ():
                    if isinstance(annotation, Mapping) and annotation.get("type") == "url_citation":
                        _append_source(sources, seen_urls, annotation)

    usage = data.get("usage")
    usage_data = usage if isinstance(usage, Mapping) else {}
    try:
        return WebSearchResult(
            response_id=response_id,
            model=model,
            text="\n".join(texts),
            sources=tuple(sources),
            search_call_count=search_call_count,
            usage=TokenUsage(
                input_tokens=usage_data.get("input_tokens", 0),
                output_tokens=usage_data.get("output_tokens", 0),
                total_tokens=usage_data.get("total_tokens", 0),
            ),
        )
    except (TypeError, ValueError) as exc:
        raise GMSResponsesError("GMS 웹 검색 응답의 필수 값이 누락되었습니다.") from exc


class GMSResponsesClient:
    """GMS 프록시를 통해 호스팅된 웹 검색을 실행한다."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        responses_api: ResponsesAPI | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        require_gms_credentials(self._settings)
        self._model = openai_model(self._settings.llm_model_agent)
        resolved_api = responses_api
        if resolved_api is None:
            client = AsyncOpenAI(
                api_key=self._settings.gms_api_key,
                base_url=openai_base_url(self._settings.gms_base_url),
                timeout=self._settings.agent_timeout_seconds,
                max_retries=1,
            )
            resolved_api = cast(ResponsesAPI, client.responses)
        self._responses_api: ResponsesAPI = resolved_api

    async def web_search(
        self,
        query: str,
        *,
        options: WebSearchOptions | None = None,
    ) -> WebSearchResult:
        """검색어를 Responses API에 전달하고 출처가 포함된 결과로 정규화한다."""
        query = query.strip()
        if not query:
            raise ValueError("웹 검색 query는 비어 있을 수 없습니다.")
        options = options or WebSearchOptions()

        try:
            response = await self._responses_api.create(
                model=self._model,
                input=query,
                tools=[
                    {
                        "type": "web_search",
                        "search_context_size": options.search_context_size,
                    }
                ],
                tool_choice="auto",
                include=["web_search_call.action.sources"],
                max_tool_calls=options.max_tool_calls,
                max_output_tokens=options.max_output_tokens,
                store=False,
            )
        except Exception as exc:
            raise GMSResponsesError("GMS 웹 검색 호출에 실패했습니다.") from exc

        return _parse_web_search_response(response)


@lru_cache
def get_gms_responses_client() -> GMSResponsesClient:
    """프로세스에서 재사용할 GMS Responses 클라이언트를 지연 생성한다."""
    return GMSResponsesClient()
