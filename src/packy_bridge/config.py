from __future__ import annotations

import asyncio
import os
import secrets
import tempfile
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

PLACEHOLDERS = {
    "change-me-now",
    "change-this-to-a-long-random-value",
    "replace-with-a-long-client-key",
    "replace-with-packycode-key",
    "replace-with-an-internal-random-key",
}


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(8787, ge=1, le=65535)
    max_body_bytes: int = Field(50 * 1024 * 1024, ge=1024, le=200 * 1024 * 1024)
    request_timeout_seconds: int = Field(900, ge=10, le=3600)


class AdminConfig(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)
    session_secret: str = Field(min_length=16, max_length=4096)


class GatewayConfig(BaseModel):
    api_keys: list[str] = Field(min_length=1)

    @field_validator("api_keys")
    @classmethod
    def valid_keys(cls, keys: list[str]) -> list[str]:
        result = [key.strip() for key in keys if key.strip()]
        if not result:
            raise ValueError("gateway.api_keys must contain at least one non-empty key")
        if len(result) != len(set(result)):
            raise ValueError("gateway.api_keys must not contain duplicates")
        return result


class UpstreamConfig(BaseModel):
    name: str = "packycode"
    base_url: str = Field(min_length=8)
    api_key: str = Field(min_length=1)
    default_model: str = Field(min_length=1)

    @field_validator("base_url")
    @classmethod
    def valid_base_url(cls, value: str) -> str:
        value = value.rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("upstream.base_url must use http:// or https://")
        return value


class ModelRoute(BaseModel):
    alias: str = Field(min_length=1, max_length=128)
    upstream_model: str = Field(min_length=1, max_length=256)
    enabled: bool = True
    # Cap OpenAI-style reasoning.effort after Claude thinking→reasoning mapping.
    # Useful when an upstream rejects values like "max" (e.g. some Grok builds).
    # Allowed: minimal, low, medium, high, xhigh, max. None = no cap.
    max_reasoning_effort: str | None = None

    @field_validator("max_reasoning_effort")
    @classmethod
    def valid_max_reasoning_effort(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        allowed = {"minimal", "low", "medium", "high", "xhigh", "max"}
        if normalized not in allowed:
            raise ValueError(
                "models.max_reasoning_effort must be one of: "
                + ", ".join(sorted(allowed))
            )
        return normalized


class LiteLLMConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(18787, ge=1, le=65535)
    master_key: str = Field(min_length=16)
    startup_timeout_seconds: int = Field(90, ge=5, le=300)


class LoggingConfig(BaseModel):
    level: str = "INFO"


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server: ServerConfig = ServerConfig()
    admin: AdminConfig
    gateway: GatewayConfig
    upstream: UpstreamConfig
    models: list[ModelRoute] = Field(min_length=1)
    litellm: LiteLLMConfig
    logging: LoggingConfig = LoggingConfig()

    @field_validator("models")
    @classmethod
    def unique_models(cls, models: list[ModelRoute]) -> list[ModelRoute]:
        aliases = [model.alias for model in models if model.enabled]
        if len(aliases) != len(set(aliases)):
            raise ValueError("enabled model aliases must be unique")
        return models

    def validate_ready(self) -> None:
        values = [self.admin.password, self.admin.session_secret, *self.gateway.api_keys,
                  self.upstream.api_key, self.litellm.master_key]
        if any(value in PLACEHOLDERS for value in values):
            raise ValueError("replace placeholder secrets in config.yaml before starting")
        if not any(model.enabled for model in self.models):
            raise ValueError("at least one model route must be enabled")

    def model_map(self) -> dict[str, str]:
        return {model.alias: model.upstream_model for model in self.models if model.enabled}

    def masked(self) -> dict[str, Any]:
        data = self.model_dump()
        data["admin"]["password"] = "********"
        data["admin"]["session_secret"] = "********"
        data["gateway"]["api_keys"] = ["********" for _ in self.gateway.api_keys]
        data["upstream"]["api_key"] = "********"
        data["litellm"]["master_key"] = "********"
        return data


class ConfigStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = asyncio.Lock()

    def load_sync(self) -> AppConfig:
        if not self.path.exists():
            example = self.path.with_name("config.example.yaml")
            if example.exists():
                self.path.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
            else:
                raise FileNotFoundError(self.path)
        data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        return AppConfig.model_validate(data)

    async def load(self) -> AppConfig:
        return await asyncio.to_thread(self.load_sync)

    async def save(self, config: AppConfig) -> None:
        config.model_validate(config.model_dump())
        payload = yaml.safe_dump(config.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
        async with self._lock:
            await asyncio.to_thread(self._atomic_save, payload)

    def _atomic_save(self, payload: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            backup = self.path.with_suffix(self.path.suffix + ".bak")
            backup.write_text(self.path.read_text(encoding="utf-8"), encoding="utf-8")
        fd, temp_name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    @staticmethod
    def merge_secrets(current: AppConfig, incoming: dict[str, Any]) -> AppConfig:
        data = dict(incoming)
        for section, fields in {
            "admin": ("password", "session_secret"),
            "upstream": ("api_key",),
            "litellm": ("master_key",),
        }.items():
            data.setdefault(section, {})
            for field in fields:
                if data[section].get(field) in (None, "", "********"):
                    data[section][field] = getattr(getattr(current, section), field)
        gateway = data.setdefault("gateway", {})
        incoming_keys = gateway.get("api_keys")
        if not incoming_keys or all(key in ("", "********") for key in incoming_keys):
            gateway["api_keys"] = current.gateway.api_keys
        return AppConfig.model_validate(data)


def config_path_from_env() -> Path:
    return Path(os.environ.get("PACKY_BRIDGE_CONFIG", "config.yaml"))


def constant_time_equal(candidate: str, expected: str) -> bool:
    return secrets.compare_digest(candidate.encode(), expected.encode())
