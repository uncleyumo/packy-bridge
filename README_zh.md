# Packy Bridge

Packy Bridge 是一个独立的 Python/FastAPI 应用：用 LiteLLM 的 Anthropic unified endpoint 将 Claude Code 的 `/v1/messages` 请求转到 PackyCode 这类仅提供 OpenAI `/v1/responses` 的上游，并附带内嵌管理 WebUI。

> LiteLLM 的 Responses adapter 仍应使用真实上游做回归验证，尤其是 SSE 和 tool_use。项目不会把“文本请求成功”误认为“Claude Code 完全兼容”。

## 文档

- [docs/README.md](docs/README.md) — 文档索引
- [WorkBuddy + LiteLLM 保姆级教程](docs/workbuddy-litellm-tutorial.md) — 把 PackyAPI 的 **Responses** 转成 **Chat Completions**，接入 WorkBuddy（独立 LiteLLM，不依赖本网关 WebUI）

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

## Claude Code 深度思考（thinking / effort）

Claude Code 的 `/effort`、`ultrathink` 等会在 `/v1/messages` 请求里带上 Anthropic `thinking`（以及可选的 `output_config.effort`）。本网关路径是：

```text
Claude Code thinking
  → packy-bridge 轻量归一（effort 上限、budget 与 max_tokens 关系）
  → LiteLLM Anthropic→Responses 适配
      thinking → reasoning.effort（按 budget 分档）
      + reasoning.summary=detailed（默认开启，便于可见 thinking）
  → PackyAPI /v1/responses
  → reasoning summary 回流为 Anthropic thinking / thinking_delta
```

### 网关已做的适配

1. **自动请求 reasoning summary**  
   LiteLLM 子进程默认设置 `LITELLM_REASONING_AUTO_SUMMARY=true`。否则很多模型只返回加密 `reasoning`，Claude Code 看不到 `thinking_delta`。
2. **按模型限制 effort 上限**  
   - 启发式：`grok*` 默认封顶 `high`（Packy 上 `effort=max` 会 400）  
   - 可在路由上显式配置：

```yaml
models:
  - alias: grok-4.5
    upstream_model: grok-4.5
    enabled: true
    max_reasoning_effort: high   # minimal|low|medium|high|xhigh|max
```

3. **修正非法 budget**  
   `thinking.type=enabled` 时，若 `budget_tokens >= max_tokens` 或过小，网关会夹到合法区间（≥1024 且 `< max_tokens`）。
4. **WebUI 测试**  
   管理页「连接测试」增加 **深度思考（流式）**，会发 `thinking: adaptive` + `output_config.effort`。

### 仍然存在的限制（上游 / LiteLLM）

- `budget_tokens` 不会原样传给 OpenAI Responses，而是被 LiteLLM 桶化为 `minimal/low/medium/high` 等 effort 档位。
- 可见 thinking 依赖上游是否返回 **reasoning summary**；gpt-5.6 即使开了 summary，摘要也可能很短。
- 历史消息里的 Anthropic `thinking` 块在进 Responses 时会被压成普通文本，**不是**原生 signature 连续性。
- 非流式 gpt-5.6 仍可能空 `output`，深度思考请只走流式（Claude Code 默认即流式）。

### 自测示例

```bash
curl -sS -N http://127.0.0.1:8787/v1/messages \
  -H "x-api-key: 你的下游 key" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{
    "model":"grok-4.5",
    "max_tokens":2048,
    "stream":true,
    "thinking":{"type":"adaptive"},
    "output_config":{"effort":"max"},
    "messages":[{"role":"user","content":"Plan briefly, then compute 17*19."}]
  }'
```

期望：SSE 中出现 `content_block` 类型 `thinking` 与/或 `thinking_delta`，随后有最终文本。对 grok，`effort=max` 会被网关降到 `high` 再转发。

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
