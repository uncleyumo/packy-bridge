# Packy Bridge

[简体中文](README_zh.md)

Packy Bridge is a self-hosted Anthropic Messages gateway for Claude Code and other Anthropic-compatible clients. It accepts Anthropic `/v1/messages` requests, authenticates them, and forwards them through an embedded LiteLLM proxy to OpenAI Responses-compatible upstreams such as PackyCode.

> [!IMPORTANT]
> Text, SSE, tool use, and reasoning behavior vary between upstream providers and models. Always validate your actual upstream with streaming and multi-turn tool calls before relying on it in production.

## Features

- Anthropic-compatible `/v1/messages` endpoint
- Streaming SSE passthrough for Claude Code
- Tool-use and tool-result support through LiteLLM's protocol adapters
- Best-effort extended thinking mapping from Anthropic `thinking` to Responses `reasoning`
- Per-model aliases and reasoning-effort caps
- API-key authentication for gateway clients
- Embedded admin UI for configuration, runtime status, and connection tests
- Managed local LiteLLM subprocess and generated provider configuration
- Health endpoint and systemd service example

## Architecture

```text
Claude Code / Anthropic client
        │
        │  POST /v1/messages
        │  x-api-key or Bearer token
        ▼
Packy Bridge :8787
  ├─ client authentication
  ├─ request-size limits
  ├─ thinking/effort normalization
  ├─ admin UI and connection tests
  └─ SSE / JSON response passthrough
        │
        │  local, authenticated request
        ▼
LiteLLM :18787
        │
        │  Anthropic Messages → OpenAI Responses
        ▼
Responses-compatible upstream
```

Port `8787` is the public application endpoint. Port `18787` is the internal LiteLLM endpoint and should remain bound to `127.0.0.1`.

## Requirements

- Python 3.11 or newer
- [uv](https://docs.astral.sh/uv/)
- An OpenAI Responses-compatible upstream URL, API key, and model

The project currently uses the Tsinghua PyPI mirror configured in `pyproject.toml`. Change or remove `[[tool.uv.index]]` if that mirror is unsuitable for your environment.

## Quick Start

### 1. Install the project

```bash
git clone <repository-url>
cd packy-bridge
uv sync --dev
```

### 2. Create a local configuration

Linux and macOS:

```bash
cp config.example.yaml config.yaml
```

PowerShell:

```powershell
Copy-Item config.example.yaml config.yaml
```

Edit `config.yaml` and replace every placeholder secret. The application refuses to start while template values remain.

At minimum, configure:

- `admin.password`: password for the admin UI
- `admin.session_secret`: long random value used to sign sessions
- `gateway.api_keys`: keys accepted from Claude Code and other clients
- `upstream.base_url`: provider's `/v1` root URL
- `upstream.api_key`: provider credential
- `upstream.default_model`: default model used by WebUI tests
- `models`: external aliases mapped to upstream model IDs
- `litellm.master_key`: private key used only between Packy Bridge and LiteLLM

Keep the admin password, gateway keys, upstream key, session secret, and LiteLLM key distinct.

Example model routes:

```yaml
upstream:
  name: packycode
  base_url: https://api.example.com/v1
  api_key: replace-with-a-real-upstream-key
  default_model: gpt-5.6

models:
  - alias: gpt-5.6
    upstream_model: gpt-5.6
    enabled: true

  - alias: grok-4.5
    upstream_model: grok-4.5
    enabled: true
    max_reasoning_effort: high
```

`max_reasoning_effort` is optional. Supported values are `minimal`, `low`, `medium`, `high`, `xhigh`, and `max`. When it is omitted, the gateway currently caps model names beginning with `grok` at `high` and leaves other models uncapped.

### 3. Start the gateway

```bash
uv run packy-bridge --config config.yaml
```

You may override the public listener without changing the YAML file:

```bash
uv run packy-bridge --config config.yaml --host 127.0.0.1 --port 8787
```

Open <http://127.0.0.1:8787/admin/login> and sign in with the configured admin credentials. Packy Bridge starts and manages LiteLLM in the same Python environment.

### 4. Configure Claude Code

PowerShell:

```powershell
$env:ANTHROPIC_BASE_URL = "http://127.0.0.1:8787"
$env:ANTHROPIC_API_KEY = "your-gateway-api-key"
$env:ANTHROPIC_MODEL = "gpt-5.6"
claude
```

Linux and macOS:

```bash
export ANTHROPIC_BASE_URL='http://127.0.0.1:8787'
export ANTHROPIC_API_KEY='your-gateway-api-key'
export ANTHROPIC_MODEL='gpt-5.6'
claude
```

`ANTHROPIC_MODEL` must match an enabled `models[].alias` value.

## Verification

Check application and LiteLLM status:

```bash
curl http://127.0.0.1:8787/health
```

Send a streaming Messages request:

```bash
curl -sS -N http://127.0.0.1:8787/v1/messages \
  -H "x-api-key: your-gateway-api-key" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{
    "model": "gpt-5.6",
    "max_tokens": 512,
    "stream": true,
    "messages": [{"role": "user", "content": "Reply with gateway-ok"}]
  }'
```

A production readiness test should also make Claude Code execute tools such as `Read`, `Edit`, and `Bash`, return `tool_result` blocks over multiple turns, and issue parallel tool calls. A successful single text request does not prove complete compatibility.

## Admin UI

The WebUI provides:

- masked configuration display and editing
- LiteLLM process status
- non-streaming text tests
- streaming text tests
- streaming tool-use tests
- streaming extended-thinking tests

Saving configuration restarts LiteLLM. If the new configuration fails, the runtime attempts to restore the previous one. Configuration saves also create a local `config.yaml.bak`, which is ignored by Git.

## Extended Thinking

Claude Code may send Anthropic `thinking` and `output_config.effort` fields. The request path is:

```text
Claude thinking
  → Packy Bridge budget and effort normalization
  → LiteLLM Anthropic-to-Responses adapter
  → Responses reasoning.effort + reasoning summary request
  → best-effort Anthropic thinking events
```

Packy Bridge:

- enables LiteLLM reasoning summaries so visible `thinking_delta` events can be produced when supported by the upstream;
- clamps enabled `budget_tokens` to Anthropic's valid relationship with `max_tokens`;
- applies an optional per-route reasoning-effort cap;
- automatically caps `grok*` models at `high` unless explicitly configured otherwise.

Limitations:

- LiteLLM maps token budgets to effort levels rather than preserving exact `budget_tokens` values.
- Visible thinking depends on the upstream returning reasoning summaries; some models return only encrypted reasoning or very short summaries.
- Historical Anthropic thinking blocks may become ordinary text during Responses conversion, so native signature continuity is not guaranteed.

## Known Upstream Compatibility Issues

The following behaviors have been observed with tested PackyCode models and may not apply to every Responses-compatible provider:

- **Prefer streaming.** Some models return HTTP 200 with an empty non-streaming Responses `output`, which becomes empty Anthropic `content`.
- **Do not force `tool_choice` unless tested.** Some upstreams reject object forms generated while translating Anthropic tool-choice requests. Claude Code's default behavior usually omits it.
- **Test SSE end to end.** Verify the complete `message_start` → `content_block_*` → `message_stop` lifecycle, not only status code 200.
- **Reasoning capabilities differ by model.** An unsupported effort such as `max` can be rejected even when lower levels work.

## Production Deployment

Bind Packy Bridge and its internal LiteLLM process to loopback addresses, then expose only Packy Bridge through an HTTPS reverse proxy. SSE connections may remain open for a long time, so configure generous proxy timeouts and disable response buffering.

Example Caddy configuration:

```caddyfile
api.example.com {
    reverse_proxy 127.0.0.1:8787 {
        flush_interval -1
        transport http {
            read_timeout 15m
            write_timeout 15m
        }
    }
}
```

A sample systemd unit is available at [`packy-bridge.service`](packy-bridge.service). Review its paths and service account before installing it.

Security checklist:

- never commit `config.yaml`, `.litellm.generated.yaml`, backups, environment files, or logs;
- use long, independent random secrets and rotate them when exposure is suspected;
- keep LiteLLM on `127.0.0.1` and do not publish its internal port;
- terminate TLS at a trusted reverse proxy;
- do not log request bodies or authorization headers;
- run the service as a dedicated, unprivileged user;
- restrict access to the admin UI at the network layer when possible.

> [!NOTE]
> The current admin session cookie is not marked `Secure` because local HTTP development is supported. Use HTTPS in production and assess this setting before exposing the admin UI beyond a trusted network.

## Development

Install development dependencies:

```bash
uv sync --dev
```

Run linting and tests:

```bash
uv run ruff check .
uv run pytest
```

The test suite uses local fakes and does not replace regression testing against a real Responses upstream.

## Configuration Files and Runtime Artifacts

| Path | Purpose | Commit? |
|---|---|---|
| `config.example.yaml` | Safe configuration template | Yes |
| `config.yaml` | Local configuration containing secrets | No |
| `.litellm.generated.yaml` | Generated LiteLLM provider configuration | No |
| `config.yaml.bak` / `*.bak` | Local configuration backups | No |
| `packy-bridge.service` | Example systemd unit | Yes |

## Project Layout

```text
src/packy_bridge/
  admin.py             Admin authentication and configuration API
  config.py            Configuration models, validation, and persistence
  gateway.py           Authenticated /v1 proxy and thinking normalization
  litellm_runtime.py   LiteLLM configuration and subprocess lifecycle
  main.py              FastAPI application and CLI entry point
  testing.py           WebUI connection tests
tests/                 Unit and gateway tests
static/                WebUI styles
config.example.yaml    Configuration template
packy-bridge.service   systemd example
```

## Troubleshooting

### The application refuses to start

Confirm that every placeholder in `config.yaml` has been replaced, the upstream URL starts with `http://` or `https://`, at least one model route is enabled, and all required secrets satisfy the configured minimum lengths.

### LiteLLM does not become ready

Check that `uv sync` completed, the internal port is available, and the upstream configuration is valid. The admin status API and `/health` expose the most recent runtime error when the application is running.

### Claude Code gets HTTP 401

Use a value from `gateway.api_keys`, not the upstream API key or `litellm.master_key`. Both `x-api-key` and `Authorization: Bearer` authentication are accepted by the gateway.

### Requests succeed but return no content

Retry with `stream: true`. If streaming works, the upstream likely has a non-streaming Responses compatibility issue. If streaming is also empty, verify the model route, provider entitlement, and LiteLLM/upstream logs.

### Tool calls fail upstream

First test plain streaming text, then test tool use without forcing `tool_choice`. Confirm that a complete tool call and subsequent `tool_result` round trip work with the selected model.

## License

This project is licensed under the [MIT License](LICENSE).
