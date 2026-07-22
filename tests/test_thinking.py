import json

import pytest
from pydantic import ValidationError

from packy_bridge.config import AppConfig
from packy_bridge.gateway import normalize_thinking_body
from packy_bridge.litellm_runtime import LiteLLMRuntime


def _config(models: list[dict] | None = None) -> AppConfig:
    return AppConfig.model_validate(
        {
            "admin": {
                "username": "admin",
                "password": "password",
                "session_secret": "s" * 32,
            },
            "gateway": {"api_keys": ["client-key"]},
            "upstream": {
                "base_url": "https://example.com/v1",
                "api_key": "upstream-key",
                "default_model": "gpt-5.6-sol",
            },
            "models": models
            or [
                {"alias": "gpt-5.6-sol", "upstream_model": "gpt-5.6-sol"},
                {"alias": "grok-4.5", "upstream_model": "grok-4.5"},
            ],
            "litellm": {"master_key": "internal-master-key-1234"},
        }
    )


def test_heuristic_caps_grok_at_high():
    assert LiteLLMRuntime._heuristic_max_reasoning_effort("grok-4.5") == "high"
    assert LiteLLMRuntime._heuristic_max_reasoning_effort("Grok-Code") == "high"
    assert LiteLLMRuntime._heuristic_max_reasoning_effort("gpt-5.6-sol") is None


def test_normalize_caps_adaptive_max_for_grok():
    config = _config()
    body = {
        "model": "grok-4.5",
        "max_tokens": 4096,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "max"},
        "messages": [{"role": "user", "content": "hi"}],
    }
    out = json.loads(normalize_thinking_body(json.dumps(body).encode(), config))
    assert out["output_config"]["effort"] == "high"


def test_normalize_leaves_gpt_max_uncapped():
    config = _config()
    body = {
        "model": "gpt-5.6-sol",
        "max_tokens": 4096,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "max"},
        "messages": [{"role": "user", "content": "hi"}],
    }
    raw = json.dumps(body).encode()
    assert normalize_thinking_body(raw, config) == raw


def test_normalize_respects_explicit_route_cap():
    config = _config(
        [
            {
                "alias": "gpt-5.6-sol",
                "upstream_model": "gpt-5.6-sol",
                "max_reasoning_effort": "medium",
            }
        ]
    )
    body = {
        "model": "gpt-5.6-sol",
        "max_tokens": 4096,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "max"},
        "messages": [{"role": "user", "content": "hi"}],
    }
    out = json.loads(normalize_thinking_body(json.dumps(body).encode(), config))
    assert out["output_config"]["effort"] == "medium"


def test_normalize_clamps_budget_tokens_to_max_tokens():
    config = _config()
    body = {
        "model": "gpt-5.6-sol",
        "max_tokens": 2048,
        "thinking": {"type": "enabled", "budget_tokens": 10000},
        "messages": [{"role": "user", "content": "hi"}],
    }
    out = json.loads(normalize_thinking_body(json.dumps(body).encode(), config))
    assert out["thinking"]["budget_tokens"] == 2047


def test_normalize_raises_tiny_budget_to_minimum():
    config = _config()
    body = {
        "model": "gpt-5.6-sol",
        "max_tokens": 4096,
        "thinking": {"type": "enabled", "budget_tokens": 10},
        "messages": [{"role": "user", "content": "hi"}],
    }
    out = json.loads(normalize_thinking_body(json.dumps(body).encode(), config))
    assert out["thinking"]["budget_tokens"] == 1024


def test_normalize_ignores_non_json():
    config = _config()
    assert normalize_thinking_body(b"not-json", config) == b"not-json"


def test_litellm_env_enables_reasoning_summary(tmp_path):
    config = _config()
    runtime = LiteLLMRuntime(config, tmp_path)
    env = runtime._subprocess_env()
    assert env["LITELLM_REASONING_AUTO_SUMMARY"] == "true"
    assert env["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"


def test_generated_config_enables_reasoning_auto_summary(tmp_path):
    config = _config()
    runtime = LiteLLMRuntime(config, tmp_path)
    generated = runtime._provider_config()
    # Only known-safe LiteLLM keys; effort caps are applied in the gateway,
    # not injected into litellm_params (unknown keys can leak to upstream).
    assert generated["litellm_settings"]["reasoning_auto_summary"] is True
    assert generated["litellm_settings"]["drop_params"] is True
    for item in generated["model_list"]:
        params = item["litellm_params"]
        assert set(params) <= {
            "model",
            "api_base",
            "api_key",
            "drop_params",
            "additional_drop_params",
        }


def test_max_reasoning_effort_validation():
    with pytest.raises(ValidationError):
        _config(
            [
                {
                    "alias": "bad",
                    "upstream_model": "bad",
                    "max_reasoning_effort": "ultra",
                }
            ]
        )
