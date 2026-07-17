from __future__ import annotations

import time
from typing import Any

import httpx


class TestRunner:
    def __init__(self, app: Any):
        self.app = app

    async def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        config = self.app.state.config
        kind = payload.get("kind", "text")
        model = payload.get("model") or config.upstream.default_model
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": min(int(payload.get("max_tokens", 128)), 4096),
            "messages": [{"role": "user", "content": payload.get("prompt", "Reply with gateway-ok")}],
        }
        if kind == "stream":
            body["stream"] = True
        if kind == "tool":
            body["tools"] = [{
                "name": "get_weather",
                "description": "Get weather for a city",
                "input_schema": {"type": "object", "properties": {"city": {"type": "string"}},
                                  "required": ["city"], "additionalProperties": False},
            }]
            body["tool_choice"] = {"type": "tool", "name": "get_weather"}
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=config.server.request_timeout_seconds) as client:
                response = await client.post(
                    f"http://{config.server.host}:{config.server.port}/v1/messages",
                    headers={"x-api-key": config.gateway.api_keys[0], "content-type": "application/json"},
                    json=body,
                )
            elapsed = round((time.perf_counter() - started) * 1000, 1)
            return {"ok": response.is_success, "status_code": response.status_code,
                    "elapsed_ms": elapsed, "response": response.json() if response.content else None}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
