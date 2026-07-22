from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .config import AppConfig, constant_time_equal
from .litellm_runtime import LiteLLMRuntime

router = APIRouter()
logger = logging.getLogger("packy_bridge.gateway")

# OpenAI-style effort ladder used after Claude thinking → Responses reasoning.
_EFFORT_RANK = {
    "minimal": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
    "xhigh": 4,
    "max": 5,
}


def _client_key(request: Request) -> str | None:
    api_key = request.headers.get("x-api-key")
    if api_key:
        return api_key
    authorization = request.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    return value if scheme.lower() == "bearer" and value else None


def _anthropic_error(status: int, message: str, error_type: str = "authentication_error") -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"type": "error", "error": {"type": error_type, "message": message}},
        headers={"request-id": "packy-bridge"},
    )


def require_gateway_key(request: Request, config: AppConfig) -> JSONResponse | None:
    candidate = _client_key(request)
    if not candidate or not any(constant_time_equal(candidate, key) for key in config.gateway.api_keys):
        return _anthropic_error(401, "Invalid API key")
    return None


def _resolve_effort_cap(config: AppConfig, model: str | None) -> str | None:
    if not model:
        return None
    for route in config.models:
        if not route.enabled:
            continue
        if route.alias == model or route.upstream_model == model:
            if route.max_reasoning_effort:
                return route.max_reasoning_effort
            return LiteLLMRuntime._heuristic_max_reasoning_effort(route.upstream_model)
    return LiteLLMRuntime._heuristic_max_reasoning_effort(model)


def _cap_effort(effort: str, cap: str) -> str:
    current = _EFFORT_RANK.get(effort)
    limit = _EFFORT_RANK.get(cap)
    if current is None or limit is None:
        return effort
    if current > limit:
        return cap
    return effort


def normalize_thinking_body(body: bytes, config: AppConfig) -> bytes:
    """Normalize Claude Code thinking params for Responses-only upstreams.

    LiteLLM maps:
      thinking.enabled + budget_tokens → reasoning.effort (bucketed)
      thinking.adaptive + output_config.effort → reasoning.effort

    Some Packy models reject high effort labels (e.g. grok-4.5 + max). Cap
    output_config.effort before LiteLLM so adaptive/max requests still work.
    Also clamps oversized thinking.budget_tokens relative to max_tokens when both
    are present — Anthropic requires budget_tokens < max_tokens.
    """
    if not body:
        return body
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return body
    if not isinstance(payload, dict):
        return body

    changed = False
    model = payload.get("model") if isinstance(payload.get("model"), str) else None
    cap = _resolve_effort_cap(config, model)

    # Cap output_config.effort for any thinking mode (adaptive uses it directly;
    # other clients may also send it). LiteLLM also degrades unknown-model
    # max→high, but explicit route caps (e.g. medium) need the gateway.
    if cap:
        output_config = payload.get("output_config")
        if isinstance(output_config, dict):
            effort = output_config.get("effort")
            if isinstance(effort, str):
                capped = _cap_effort(effort.strip().lower(), cap)
                if capped != effort:
                    output_config["effort"] = capped
                    changed = True

    thinking = payload.get("thinking")
    if isinstance(thinking, dict) and thinking.get("type") == "enabled":
        # Ensure budget_tokens is valid vs max_tokens.
        budget = thinking.get("budget_tokens")
        max_tokens = payload.get("max_tokens")
        if isinstance(budget, int) and isinstance(max_tokens, int) and max_tokens > 1:
            # Anthropic: budget_tokens < max_tokens, minimum 1024 when enabled.
            max_budget = max(1024, max_tokens - 1)
            if budget > max_budget:
                thinking["budget_tokens"] = max_budget
                changed = True
            elif budget < 1024:
                thinking["budget_tokens"] = 1024
                changed = True

    if not changed:
        return body
    logger.debug("normalized thinking body for model=%s cap=%s", model, cap)
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


async def _body_stream(response: httpx.Response) -> AsyncIterator[bytes]:
    async for chunk in response.aiter_raw():
        yield chunk


@router.api_route("/v1/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], response_model=None)
async def proxy_v1(path: str, request: Request):
    config: AppConfig = request.app.state.config
    auth_error = require_gateway_key(request, config)
    if auth_error:
        return auth_error
    body = await request.body()
    if len(body) > config.server.max_body_bytes:
        return _anthropic_error(413, "Request body is too large", "invalid_request_error")

    # Only rewrite JSON messages payloads; other /v1/* paths stay opaque.
    if path == "messages" or path.endswith("/messages"):
        body = normalize_thinking_body(body, config)

    target = f"http://{config.litellm.host}:{config.litellm.port}/v1/{path}"
    headers = {
        "content-type": request.headers.get("content-type", "application/json"),
        "accept": request.headers.get("accept", "application/json"),
        "authorization": f"Bearer {config.litellm.master_key}",
    }
    for name in ("anthropic-version", "anthropic-beta"):
        if request.headers.get(name):
            headers[name] = request.headers[name]

    client: httpx.AsyncClient = request.app.state.http_client
    try:
        upstream = await client.send(
            client.build_request(request.method, target, content=body, headers=headers),
            stream=True,
        )
    except httpx.HTTPError as exc:
        return _anthropic_error(502, f"Gateway upstream unavailable: {exc}", "api_error")

    response_headers = {
        name: value
        for name, value in upstream.headers.items()
        if name.lower() in {"content-type", "cache-control", "x-request-id", "retry-after"}
    }
    if "text/event-stream" in upstream.headers.get("content-type", ""):
        return StreamingResponse(
            _close_stream(upstream),
            status_code=upstream.status_code,
            headers=response_headers,
            media_type="text/event-stream",
        )
    data = await upstream.aread()
    await upstream.aclose()
    try:
        payload: Any = json.loads(data)
    except json.JSONDecodeError:
        payload = {"type": "error", "error": {"type": "api_error", "message": data.decode(errors="replace")}}
    return JSONResponse(status_code=upstream.status_code, content=payload, headers=response_headers)


async def _close_stream(response: httpx.Response) -> AsyncIterator[bytes]:
    try:
        async for chunk in response.aiter_raw():
            yield chunk
    finally:
        await response.aclose()


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    runtime = request.app.state.runtime
    return {"status": "ok", "gateway": "packy-bridge", "litellm": runtime.status()}
