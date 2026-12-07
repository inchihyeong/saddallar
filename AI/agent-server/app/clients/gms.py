"""GMS 프록시를 OpenAI SDK에서 사용하기 위한 공통 값 정규화."""

GMS_OPENAI_TARGET_PATH = "api.openai.com/v1"


def openai_base_url(gms_base_url: str) -> str:
    """GMS 프록시 주소를 OpenAI SDK용 base URL로 변환한다.

    GMS는 ``/gmsapi/`` 뒤 첫 경로를 대상 도메인으로 해석하므로 OpenAI SDK가
    ``responses``나 ``chat/completions``를 덧붙이기 전에 원본 OpenAI 대상
    도메인과 버전을 포함해야 한다.
    """
    base_url = gms_base_url.strip().rstrip("/")
    if base_url.endswith(f"/{GMS_OPENAI_TARGET_PATH}"):
        return base_url
    return f"{base_url}/{GMS_OPENAI_TARGET_PATH}"


def openai_model(model: str) -> str:
    """GMS가 허용하는 OpenAI 모델 ID로 정규화한다."""
    normalized = model.strip()
    if normalized.startswith("gpt-"):
        return normalized
    return f"gpt-{normalized}"
