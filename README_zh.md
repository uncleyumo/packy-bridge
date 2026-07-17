# Packy Bridge

Packy Bridge 是一个独立的 Python/FastAPI 应用：用 LiteLLM 的 Anthropic unified endpoint 将 Claude Code 的 `/v1/messages` 请求转到 PackyCode 这类仅提供 OpenAI `/v1/responses` 的上游，并附带内嵌管理 WebUI。

> LiteLLM 的 Responses adapter 仍应使用真实上游做回归验证，尤其是 SSE 和 tool_use。项目不会把“文本请求成功”误认为“Claude Code 完全兼容”。

## 快速开始

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。项目的 `pyproject.toml` 已配置清华 PyPI 镜像：

```bash
cd packy-bridge
copy config.example.yaml config.yaml       # Windows PowerShell 可用 Copy-Item
uv sync --dev
```

编辑 `config.yaml`，至少替换：

- `admin.password`
- `admin.session_secret`
- `gateway.api_keys`
- `upstream.base_url`
- `upstream.api_key`
- `upstream.default_model`
- `litellm.master_key`

通常 `upstream.base_url` 填供应商的 `/v1` 根地址，LiteLLM 会从 Anthropic `/v1/messages` 的路由选择 Responses adapter。若 PackyCode 使用特殊路径，请先在 WebUI 测试并检查 LiteLLM 日志。

启动：

```bash
uv run packy-bridge --config config.yaml
```

访问 `http://127.0.0.1:8787/admin/login`，使用 YAML 中的管理员账号登录。首次启动会在同一 uv 环境中启动本机 LiteLLM 子进程，内部只监听 `127.0.0.1:18787`。

## Claude Code

```bash
$env:ANTHROPIC_BASE_URL = "http://127.0.0.1:8787"
$env:ANTHROPIC_API_KEY = "config.yaml 中 gateway.api_keys 的值"
$env:ANTHROPIC_MODEL = "gpt-5.6-sol"
```

Linux/macOS：

```bash
export ANTHROPIC_BASE_URL=http://127.0.0.1:8787
export ANTHROPIC_API_KEY='你的下游 API key'
export ANTHROPIC_MODEL='gpt-5.6-sol'
```

## 测试

```bash
curl http://127.0.0.1:8787/health
# 用流式（PackyCode 非流式会返回空内容）
curl -sS -N http://127.0.0.1:8787/v1/messages \
  -H "x-api-key: 你的下游 key" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{"model":"gpt-5.6-sol","max_tokens":512,"stream":true,"messages":[{"role":"user","content":"What is 2+2?"}]}'
```

WebUI 的测试面板支持流式文本、工具调用（流式）和非流式文本。生产验收还应使用 Claude Code 实际执行包含 Bash/Read/Edit 的任务，并测试 `tool_result` 多轮和并行工具调用。

## PackyCode 上游已知兼容性

针对 `gpt-5.6` 系列在 PackyCode 上的实测结论（重要）：

- **必须使用流式**。PackyCode 的非流式 `/v1/responses` 会返回 `output: []` 空内容（即使 HTTP 200、`output_tokens` 非零），LiteLLM 忠实转成 Anthropic 的 `content: []`。测试面板的「非流式文本」因此会标红并提示——这是上游行为，不是网关缺陷。Claude Code 实际调用走流式，不受影响。
- **不要强制 `tool_choice`**。PackyCode 只接受字符串 `tool_choice` 或 `{"type":"function",...}`；LiteLLM 会把 Anthropic 的 `{"type":"auto"}`/指定工具转成上游不认的对象，导致 400/500。省略 `tool_choice`（让模型自主决定，Claude Code 的默认行为）时，工具调用端到端正常。
- 流式下文本、工具调用（`tool_use` + `input_json_delta`）、完整 SSE 生命周期（`message_start`→`content_block_*`→`message_stop`）均验证可用。

## 生产部署

应用建议只监听回环地址，通过 Caddy/Nginx 暴露 HTTPS：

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

不要把 `config.yaml`、`.litellm.generated.yaml`、日志或备份提交到 Git；这些文件包含密钥。Caddy 日志不要记录请求体。systemd 服务应使用独立非 root 用户，并设置 `NoNewPrivileges=true`、`ProtectSystem=strict`。
