from __future__ import annotations

import json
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
        # Thinking needs headroom for reasoning tokens + final text.
        default_max = 2048 if kind == "thinking" else 512
        max_tokens = min(int(payload.get("max_tokens", default_max)), 8192)
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": payload.get("prompt", "Reply with gateway-ok")}],
        }
        if kind in ("stream", "tool", "thinking"):
            # PackyCode's non-streaming /v1/responses returns empty output, so
            # stream/tool/thinking tests run over SSE, which mirrors how Claude
            # Code actually calls the gateway.
            body["stream"] = True
        if kind == "tool":
            body["messages"] = [{
                "role": "user",
                "content": payload.get("prompt") or "What is the weather in Paris? Use the tool.",
            }]
            body["tools"] = [{
                "name": "get_weather",
                "description": "Get the current weather for a city",
                "input_schema": {"type": "object", "properties": {"city": {"type": "string"}},
                                  "required": ["city"], "additionalProperties": False},
            }]
            # Intentionally omit tool_choice. PackyCode's Responses endpoint only
            # accepts a string tool_choice or {"type":"function",...}; LiteLLM
            # translates Anthropic's {"type":"auto"} into an object {"type":"auto"}
            # which the upstream rejects. Leaving it unset lets the model decide,
            # which is what Claude Code sends by default and works end to end.
        if kind == "thinking":
            body["messages"] = [{
                "role": "user",
                "content": payload.get("prompt")
                or "Plan briefly, then compute 17*19. Put the final number on its own line.",
            }]
            # Match Claude Code adaptive thinking + high effort. Gateway caps
            # effort per model (e.g. grok max→high) before LiteLLM mapping.
            body["thinking"] = {"type": "adaptive"}
            body["output_config"] = {"effort": payload.get("effort") or "high"}

        url = f"http://{config.server.host}:{config.server.port}/v1/messages"
        headers = {
            "x-api-key": config.gateway.api_keys[0],
            "content-type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        started = time.perf_counter()
        try:
            if body.get("stream"):
                return await self._run_stream(url, headers, body, started, kind=kind)
            return await self._run_json(url, headers, body, started)
        except Exception as exc:
            return {"ok": False, "error": str(exc),
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}

    async def _run_json(self, url: str, headers: dict[str, str], body: dict[str, Any],
                        started: float) -> dict[str, Any]:
        config = self.app.state.config
        async with httpx.AsyncClient(timeout=config.server.request_timeout_seconds) as client:
            response = await client.post(url, headers=headers, json=body)
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        data = response.json() if response.content else None
        result: dict[str, Any] = {
            "status_code": response.status_code,
            "elapsed_ms": elapsed,
            "response": data,
        }
        if not response.is_success:
            result["ok"] = False
            return result
        # PackyCode's non-streaming /v1/responses returns an empty output even
        # on HTTP 200, so a 200 alone does not prove the model produced text.
        # Treat empty content as a failure and point the user at streaming.
        content = (data or {}).get("content") if isinstance(data, dict) else None
        has_text = bool(content) and any(
            block.get("type") == "text" and block.get("text") for block in content
        )
        has_tool = bool(content) and any(block.get("type") == "tool_use" for block in content)
        if has_text or has_tool:
            result["ok"] = True
        else:
            result["ok"] = False
            result["warning"] = (
                "上游返回 200 但 content 为空。PackyCode 的非流式 /v1/responses "
                "已知会返回空内容——请改用「流式文本」测试，Claude Code 实际也走流式。"
            )
        return result

    async def _run_stream(
        self,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any],
        started: float,
        kind: str = "stream",
    ) -> dict[str, Any]:
        config = self.app.state.config
        text = ""
        thinking = ""
        tool_uses = 0
        thinking_blocks = 0
        events: list[str] = []
        status_code = 0
        async with httpx.AsyncClient(timeout=config.server.request_timeout_seconds) as client:
            async with client.stream("POST", url, headers=headers, json=body) as response:
                status_code = response.status_code
                async for line in response.aiter_lines():
                    line = line.strip()
                    if line.startswith("event:"):
                        events.append(line[6:].strip())
                    elif line.startswith("data:"):
                        raw = line[5:].strip()
                        if not raw or raw == "[DONE]":
                            continue
                        try:
                            evt = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        evt_type = evt.get("type")
                        if evt_type:
                            events.append(evt_type)
                        if evt_type == "content_block_delta":
                            delta = evt.get("delta", {})
                            if delta.get("type") == "text_delta":
                                text += delta.get("text", "")
                            elif delta.get("type") == "thinking_delta":
                                thinking += delta.get("thinking", "")
                        elif evt_type == "content_block_start":
                            block = evt.get("content_block", {}) or {}
                            if block.get("type") == "tool_use":
                                tool_uses += 1
                            elif block.get("type") == "thinking":
                                thinking_blocks += 1
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        if kind == "thinking":
            # Success = HTTP OK + final text. Visible thinking is best-effort:
            # some models only emit encrypted reasoning unless summary is on.
            ok = status_code == 200 and bool(text)
        else:
            ok = status_code == 200 and bool(text or tool_uses)
        result: dict[str, Any] = {
            "ok": ok,
            "status_code": status_code,
            "elapsed_ms": elapsed,
            "text": text,
            "thinking": thinking,
            "thinking_blocks": thinking_blocks,
            "thinking_chars": len(thinking),
            "tool_use_blocks": tool_uses,
            "event_count": len(events),
            "events": _unique_counts(events),
        }
        if kind == "thinking" and ok and not (thinking or thinking_blocks):
            result["warning"] = (
                "请求成功且有最终文本，但未观察到 thinking/thinking_delta。"
                "上游可能只返回加密 reasoning；确认 LiteLLM 已启用 "
                "LITELLM_REASONING_AUTO_SUMMARY，或换 grok 等会吐 summary 的模型。"
            )
        elif not ok:
            result["warning"] = "流式响应未产生文本或工具调用；检查上游与模型是否可用。"
        return result


def _unique_counts(items: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    return counts
