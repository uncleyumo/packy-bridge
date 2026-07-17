from packy_bridge.config import AppConfig, ConfigStore


def sample() -> AppConfig:
    return AppConfig.model_validate({
        "admin": {"username": "admin", "password": "strong-password", "session_secret": "x" * 32},
        "gateway": {"api_keys": ["client-key"]},
        "upstream": {"base_url": "https://example.com/v1", "api_key": "upstream-key", "default_model": "gpt-5.6"},
        "models": [{"alias": "gpt-5.6", "upstream_model": "gpt-5.6"}],
        "litellm": {"master_key": "internal-master-key-1234"},
    })


def test_model_map_and_mask():
    config = sample()
    assert config.model_map() == {"gpt-5.6": "gpt-5.6"}
    masked = config.masked()
    assert masked["upstream"]["api_key"] == "********"
    assert masked["gateway"]["api_keys"] == ["********"]


def test_atomic_save(tmp_path):
    store = ConfigStore(tmp_path / "config.yaml")
    config = sample()
    import asyncio
    asyncio.run(store.save(config))
    assert store.load_sync().upstream.default_model == "gpt-5.6"


def test_placeholder_rejected():
    data = sample().model_dump()
    data["upstream"]["api_key"] = "replace-with-packycode-key"
    config = AppConfig.model_validate(data)
    try:
        config.validate_ready()
    except ValueError as exc:
        assert "placeholder" in str(exc)
    else:
        raise AssertionError("placeholder should be rejected")
