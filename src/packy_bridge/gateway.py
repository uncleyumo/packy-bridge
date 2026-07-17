from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .config import AppConfig, constant_time_equal

router = APIRouter()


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
