# Packy Bridge

A self-hosted FastAPI application with an embedded admin UI and a LiteLLM-backed Anthropic Messages gateway for OpenAI Responses-only upstreams.

Supports Claude Code streaming, tools, and best-effort extended thinking (`thinking` → Responses `reasoning`, with summary injection and per-model effort caps).

See [README_zh.md](README_zh.md) for setup, security, Claude Code configuration, and thinking compatibility notes.

## Docs

- [docs/README.md](docs/README.md) — documentation index
- [WorkBuddy + LiteLLM tutorial (zh)](docs/workbuddy-litellm-tutorial.md) — convert PackyAPI **Responses** to OpenAI **Chat Completions** for WorkBuddy
