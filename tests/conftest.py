import pytest
from starlette.requests import Request

from packy_bridge.config import AppConfig


@pytest.fixture
def sample_config() -> AppConfig:
    return AppConfig.model_validate({
        "admin": {"username": "admin", "password": "password", "session_secret": "s" * 32},
        "gateway": {"api_keys": ["client-key"]},
        "upstream": {"base_url": "https://example.com/v1", "api_key": "upstream-key", "default_model": "gpt-5.6"},
        "models": [{"alias": "gpt-5.6", "upstream_model": "gpt-5.6"}],
        "litellm": {"master_key": "internal-master-key-1234"},
    })


@pytest.fixture
def client_request():
    def factory(headers=None):
        scope = {"type": "http", "method": "GET", "path": "/", "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]}
        return Request(scope)
    return factory
