from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import httpx
import yaml

from .config import AppConfig


class LiteLLMRuntime:
    """Owns a local LiteLLM proxy process and its generated configuration."""

    def __init__(self, config: AppConfig, workdir: Path):
        self.config = config
        self.workdir = workdir
        self.generated_path = workdir / ".litellm.generated.yaml"
        self.process: asyncio.subprocess.Process | None = None
        self.last_error: str | None = None
        self._lock = asyncio.Lock()

    @staticmethod
    def _litellm_executable() -> str:
        scripts_dir = Path(sys.executable).parent
        candidate = scripts_dir / ("litellm.exe" if os.name == "nt" else "litellm")
        return str(candidate)

    def _subprocess_env(self) -> dict[str, str]:
        # Use LiteLLM's bundled cost map instead of fetching it from GitHub on
        # startup. The remote map is only used for spend tracking and the custom
        # PackyCode models are not in it anyway, so skipping the download avoids
        # slow/failed startups on restricted networks.
        #
        # LITELLM_REASONING_AUTO_SUMMARY makes the Anthropic→Responses adapter
        # attach reasoning.summary="detailed" when Claude Code enables thinking.
        # Without this, many Packy/OpenAI-style models return only encrypted
        # reasoning (no visible thinking_delta for Claude Code).
        return {
            **os.environ,
            "LITELLM_MASTER_KEY": self.config.litellm.master_key,
            "LITELLM_LOCAL_MODEL_COST_MAP": "True",
            "LITELLM_REASONING_AUTO_SUMMARY": "true",
        }

    @staticmethod
    def _heuristic_max_reasoning_effort(upstream_model: str) -> str | None:
        """Best-effort effort cap when the route does not set one explicitly.

        PackyAPI's grok-4.5 rejects reasoning.effort=max with
        "Invalid reasoning effort". GPT-5.6 series accepts max. Custom models
        are absent from LiteLLM's cost map, so capability-based normalization
        alone is not enough.
        """
        name = upstream_model.strip().lower()
        if name.startswith("grok"):
            return "high"
        return None

    def _provider_config(self) -> dict[str, Any]:
        # LiteLLM's OpenAI Responses adapter is selected by the Anthropic unified
        # endpoint when the target is an OpenAI model. The custom endpoint uses
        # the provider's /v1 root; LiteLLM appends /responses.
        model_list = []
        for route in self.config.models:
            if not route.enabled:
                continue
            model_list.append(
                {
                    "model_name": route.alias,
                    "litellm_params": {
                        "model": f"openai/{route.upstream_model}",
                        "api_base": self.config.upstream.base_url,
                        "api_key": self.config.upstream.api_key,
                        # PackyCode's /v1/responses rejects the OpenAI-standard
                        # `user` param that Claude Code sends via metadata.user_id
                        # (returns "Unsupported parameter: user"). drop_params only
                        # strips params LiteLLM thinks OpenAI dislikes, and `user`
                        # is standard, so it must be dropped explicitly here.
                        "drop_params": True,
                        "additional_drop_params": ["user"],
                    },
                }
            )
        return {
            "model_list": model_list,
            "general_settings": {"master_key": self.config.litellm.master_key},
            "litellm_settings": {
                "drop_params": True,
                # Opt-in LiteLLM flag (env also set). Keeps summary injection on
                # even if a future LiteLLM prefers config over env.
                "reasoning_auto_summary": True,
            },
        }

    def write_generated_config(self) -> None:
        self.generated_path.write_text(
            yaml.safe_dump(self._provider_config(), sort_keys=False), encoding="utf-8"
        )
        try:
            os.chmod(self.generated_path, 0o600)
        except OSError:
            pass

    async def start(self) -> None:
        async with self._lock:
            if self.process and self.process.returncode is None:
                return
            self.write_generated_config()
            command = [
                self._litellm_executable(),
                "--config",
                str(self.generated_path),
                "--host",
                self.config.litellm.host,
                "--port",
                str(self.config.litellm.port),
                "--num_workers",
                "1",
            ]
            self.process = await asyncio.create_subprocess_exec(
                *command,
                cwd=self.workdir,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._subprocess_env(),
            )
            try:
                await self.wait_ready()
                self.last_error = None
            except Exception as exc:
                self.last_error = str(exc)
                process, self.process = self.process, None
                if process and process.returncode is None:
                    process.terminate()
                    try:
                        await asyncio.wait_for(process.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        process.kill()
                        await process.wait()
                raise

    async def wait_ready(self) -> None:
        url = f"http://{self.config.litellm.host}:{self.config.litellm.port}/health/liveliness"
        timeout = self.config.litellm.startup_timeout_seconds
        async with httpx.AsyncClient(timeout=2) as client:
            for _ in range(timeout * 2):
                if self.process and self.process.returncode is not None:
                    error = await self.read_stderr()
                    raise RuntimeError(f"LiteLLM exited during startup: {error[-2000:]}")
                try:
                    response = await client.get(url)
                    if response.status_code < 500:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.5)
        raise TimeoutError(f"LiteLLM did not become ready within {timeout}s")

    async def stop(self) -> None:
        async with self._lock:
            process, self.process = self.process, None
            if not process:
                return
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=10)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()

    async def restart(self, config: AppConfig) -> None:
        async with self._lock:
            old_config, self.config = self.config, config
            try:
                if self.process and self.process.returncode is None:
                    self.process.terminate()
                    await asyncio.wait_for(self.process.wait(), timeout=10)
                self.process = None
                self.write_generated_config()
                await self._start_unlocked()
            except Exception:
                failed = self.process
                self.config = old_config
                self.process = None
                if failed and failed.returncode is None:
                    failed.terminate()
                    try:
                        await asyncio.wait_for(failed.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        failed.kill()
                        await failed.wait()
                try:
                    await self._start_unlocked()
                    self.last_error = "New configuration failed; restored previous LiteLLM configuration"
                except Exception as restore_error:
                    self.last_error = f"LiteLLM restart and rollback failed: {restore_error}"
                raise

    async def _start_unlocked(self) -> None:
        self.write_generated_config()
        self.process = await asyncio.create_subprocess_exec(
            self._litellm_executable(), "--config", str(self.generated_path),
            "--host", self.config.litellm.host, "--port", str(self.config.litellm.port),
            "--num_workers", "1", cwd=self.workdir,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=self._subprocess_env(),
        )
        await self.wait_ready()

    async def read_stderr(self) -> str:
        if not self.process or not self.process.stderr:
            return ""
        # Avoid waiting forever on a running process; this is only startup diagnostics.
        try:
            data = await asyncio.wait_for(self.process.stderr.read(8192), timeout=0.2)
        except asyncio.TimeoutError:
            return ""
        return data.decode(errors="replace")

    def status(self) -> dict[str, Any]:
        return {
            "running": bool(self.process and self.process.returncode is None),
            "pid": self.process.pid if self.process else None,
            "internal_url": f"http://{self.config.litellm.host}:{self.config.litellm.port}",
            "last_error": self.last_error,
        }
