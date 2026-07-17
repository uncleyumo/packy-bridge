---
name: verify
description: Launch Packy Bridge and verify its HTTP and WebUI runtime surfaces.
---

1. Copy `config.example.yaml` to a temporary `config.yaml` and replace every placeholder secret.
2. Run `uv sync --dev`, then launch with `uv run packy-bridge --config config.yaml`.
3. Wait for both LiteLLM and Uvicorn startup completion.
4. Drive `/health`, unauthenticated `/v1/messages`, `/admin/login`, and an authenticated request when a real/mock Responses upstream is available.
5. Stop the process and delete temporary `config.yaml` and `.litellm.generated.yaml` because they contain secrets.

The default example upstream is deliberately invalid, so full model conversion requires a configured PackyCode or mock Responses endpoint.
