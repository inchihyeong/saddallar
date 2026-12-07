"""GMS(OpenAI 호환 게이트웨이) LLM 클라이언트.

GMS는 OpenAI 규격을 그대로 따르므로 base_url과 api_key만 교체하면 된다.
모듈 import 시점에 키를 요구하지 않도록 지연 생성한다.
"""

from functools import lru_cache

from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from app.clients.gms import openai_base_url, openai_model
from app.config import get_settings, require_gms_credentials


@lru_cache
def get_llm(model: str | None = None) -> ChatOpenAI:
    """지정한 모델의 ChatOpenAI 인스턴스를 반환한다.

    model을 생략하면 agent 노드용 모델(llm_model_agent)을 사용한다.
    보조 노드는 get_llm(settings.llm_model_utility)로 저비용 모델을 명시한다.
    """
    settings = get_settings()
    require_gms_credentials(settings)

    return ChatOpenAI(
        model=openai_model(model or settings.llm_model_agent),
        base_url=openai_base_url(settings.gms_base_url),
        api_key=SecretStr(settings.gms_api_key),
        temperature=settings.llm_temperature,
    )
