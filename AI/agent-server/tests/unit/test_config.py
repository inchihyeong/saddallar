"""설정 모듈은 .env나 GMS 키 없이도 import/생성이 가능해야 한다."""

import pytest

from app.config import Settings, require_gms_credentials


def test_settings_instantiates_without_env():
    settings = Settings(_env_file=None)

    assert settings.llm_model_agent == "5.4-mini"
    assert settings.llm_model_utility == "5.4-nano"
    assert settings.mcp_server_url.endswith("/mcp")
    assert settings.recursion_limit > 0


def test_require_gms_credentials_raises_when_missing():
    settings = Settings(_env_file=None)

    with pytest.raises(RuntimeError, match="GMS_BASE_URL"):
        require_gms_credentials(settings)


def test_require_gms_credentials_passes_when_present():
    settings = Settings(_env_file=None, gms_base_url="https://gms.example/v1", gms_api_key="k")

    require_gms_credentials(settings)
