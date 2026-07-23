# Packy Bridge

[English](README.md)

Packy Bridge 是一个面向 Claude Code 和其他 Anthropic 兼容客户端的自托管 Anthropic Messages 网关。它接收并鉴权 Anthropic `/v1/messages` 请求，再通过内嵌的 LiteLLM 代理，将请求转发到 PackyCode 等兼容 OpenAI Responses 的上游。

> [!IMPORTANT]
> 文本、SSE、工具调用和推理行为会因上游供应商与模型而异。投入生产前，请务必使用真实上游验证流式响应和多轮工具调用，不要把单次文本请求成功等同于完整兼容。

## 功能特性

- 提供 Anthropic 兼容的 `/v1/messages` 端点
- 为 Claude Code 透传流式 SSE 响应
- 通过 LiteLLM 协议适配器支持工具调用与 `tool_result`
- 将 Anthropic `thinking` 尽力映射到 Responses `reasoning`
- 支持模型别名和每模型推理强度上限
- 使用 API Key 鉴权网关客户端
- 内嵌管理 WebUI，可编辑配置、查看状态并执行连接测试
- 自动管理本地 LiteLLM 子进程及其生成配置
- 提供健康检查端点和 systemd 服务示例

## 架构

```text
Claude Code / Anthropic 客户端
        │
        │  POST /v1/messages
        │  x-api-key 或 Bearer token
        ▼
Packy Bridge :8787
  ├─ 客户端鉴权
  ├─ 请求体大小限制
  ├─ thinking / effort 归一化
  ├─ 管理 WebUI 与连接测试
  └─ SSE / JSON 响应透传
        │
        │  本机鉴权请求
        ▼
LiteLLM :18787
        │
        │  Anthropic Messages → OpenAI Responses
        ▼
兼容 Responses 的上游
```

`8787` 是应用对外提供服务的端口；`18787` 是 LiteLLM 内部端口，应始终绑定到 `127.0.0.1`。

## 环境要求

- Python 3.11 或更高版本
- [uv](https://docs.astral.sh/uv/)
- 一个兼容 OpenAI Responses 的上游地址、API Key 和模型

项目目前在 `pyproject.toml` 中配置了清华 PyPI 镜像。如果该镜像不适合你的网络环境，请修改或删除 `[[tool.uv.index]]`。

## 快速开始

### 1. 安装项目

```bash
git clone <repository-url>
cd packy-bridge
uv sync --dev
```

### 2. 创建本地配置

Linux 与 macOS：

```bash
cp config.example.yaml config.yaml
```

PowerShell：

```powershell
Copy-Item config.example.yaml config.yaml
```

编辑 `config.yaml` 并替换所有占位密钥。只要模板值仍然存在，应用就会拒绝启动。

至少需要配置：

- `admin.password`：管理 WebUI 密码
- `admin.session_secret`：用于签名会话的长随机值
- `gateway.api_keys`：Claude Code 和其他客户端使用的 Key
- `upstream.base_url`：上游供应商的 `/v1` 根地址
- `upstream.api_key`：上游凭据
- `upstream.default_model`：WebUI 测试默认使用的模型
- `models`：对外模型别名与上游模型 ID 的映射
- `litellm.master_key`：仅供 Packy Bridge 与 LiteLLM 内部通信的密钥

管理密码、网关 Key、上游 Key、会话密钥和 LiteLLM 内部 Key 应彼此独立。

模型路由示例：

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

`max_reasoning_effort` 可选，支持 `minimal`、`low`、`medium`、`high`、`xhigh` 和 `max`。未配置时，网关目前会把名称以 `grok` 开头的模型自动限制到 `high`，其他模型不额外限制。

### 3. 启动网关

```bash
uv run packy-bridge --config config.yaml
```

也可以在不修改 YAML 的情况下覆盖对外监听地址：

```bash
uv run packy-bridge --config config.yaml --host 127.0.0.1 --port 8787
```

访问 <http://127.0.0.1:8787/admin/login>，使用配置中的管理员账号登录。Packy Bridge 会在同一 Python 环境中启动并管理 LiteLLM。

### 4. 配置 Claude Code

PowerShell：

```powershell
$env:ANTHROPIC_BASE_URL = "http://127.0.0.1:8787"
$env:ANTHROPIC_API_KEY = "你的网关 API Key"
$env:ANTHROPIC_MODEL = "gpt-5.6"
claude
```

Linux 与 macOS：

```bash
export ANTHROPIC_BASE_URL='http://127.0.0.1:8787'
export ANTHROPIC_API_KEY='你的网关 API Key'
export ANTHROPIC_MODEL='gpt-5.6'
claude
```

`ANTHROPIC_MODEL` 必须与某个已启用的 `models[].alias` 一致。

## 验证

检查应用与 LiteLLM 状态：

```bash
curl http://127.0.0.1:8787/health
```

发送流式 Messages 请求：

```bash
curl -sS -N http://127.0.0.1:8787/v1/messages \
  -H "x-api-key: 你的网关 API Key" \
  -H "anthropic-version: 2023-06-01" \
  -H "content-type: application/json" \
  -d '{
    "model": "gpt-5.6",
    "max_tokens": 512,
    "stream": true,
    "messages": [{"role": "user", "content": "回复 gateway-ok"}]
  }'
```

生产验收还应让 Claude Code 实际执行 `Read`、`Edit`、`Bash` 等工具，验证多轮 `tool_result` 回传和并行工具调用。单次文本请求成功不能证明完整兼容。

## 管理 WebUI

WebUI 提供：

- 脱敏后的配置展示与编辑
- LiteLLM 进程状态
- 非流式文本测试
- 流式文本测试
- 流式工具调用测试
- 流式深度思考测试

保存配置会重启 LiteLLM。如果新配置启动失败，运行时会尝试恢复旧配置。保存时还会生成本地 `config.yaml.bak`，该文件已被 Git 忽略。

## 深度思考

Claude Code 可能发送 Anthropic `thinking` 和 `output_config.effort` 字段，请求链路如下：

```text
Claude thinking
  → Packy Bridge 对 budget 和 effort 归一化
  → LiteLLM Anthropic-to-Responses 适配器
  → Responses reasoning.effort + reasoning summary 请求
  → 尽力转换回 Anthropic thinking 事件
```

Packy Bridge 会：

- 启用 LiteLLM reasoning summary，以便上游支持时生成可见的 `thinking_delta`；
- 将启用状态下的 `budget_tokens` 修正到与 `max_tokens` 合法的关系；
- 应用可选的每路由推理强度上限；
- 在未显式配置时将 `grok*` 模型自动限制到 `high`。

限制：

- LiteLLM 会把 token budget 映射为 effort 档位，而不是原样保留 `budget_tokens`。
- 可见 thinking 依赖上游返回 reasoning summary；部分模型只返回加密 reasoning，或只给出很短的摘要。
- 历史 Anthropic thinking 块在转换到 Responses 时可能变成普通文本，因此无法保证原生 signature 连续性。

## 已知上游兼容性问题

以下行为来自已测试的 PackyCode 模型，不一定适用于所有兼容 Responses 的供应商：

- **优先使用流式。** 部分模型的非流式 Responses 请求会返回 HTTP 200，但 `output` 为空，最终表现为 Anthropic `content` 为空。
- **未经验证不要强制 `tool_choice`。** 某些上游会拒绝 Anthropic 工具选择转换后生成的对象形式。Claude Code 默认通常不发送该字段。
- **端到端验证 SSE。** 应检查完整的 `message_start` → `content_block_*` → `message_stop` 生命周期，而不只是 HTTP 200。
- **不同模型的推理能力不同。** 即使较低 effort 可用，`max` 等更高强度也可能被上游拒绝。

## 生产部署

建议将 Packy Bridge 和内部 LiteLLM 都绑定到回环地址，只通过 HTTPS 反向代理暴露 Packy Bridge。SSE 连接可能长时间保持，因此代理需要较长的超时时间，并关闭响应缓冲。

Caddy 示例：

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

仓库提供 [`packy-bridge.service`](packy-bridge.service) 作为 systemd 示例。安装前请根据实际环境修改路径和服务账号。

安全检查清单：

- 不要提交 `config.yaml`、`.litellm.generated.yaml`、备份、环境变量文件或日志；
- 使用长且互不相同的随机密钥，怀疑泄露时立即轮换；
- LiteLLM 仅监听 `127.0.0.1`，不要暴露其内部端口；
- 通过可信反向代理终止 TLS；
- 不要记录请求体或鉴权头；
- 使用独立的非特权用户运行服务；
- 条件允许时，在网络层限制管理 WebUI 的访问范围。

> [!NOTE]
> 当前管理会话 Cookie 没有标记 `Secure`，以便支持本地 HTTP 开发。生产环境必须使用 HTTPS，并在把管理界面暴露到可信网络之外前评估该设置。

## 开发

安装开发依赖：

```bash
uv sync --dev
```

执行代码检查和测试：

```bash
uv run ruff check .
uv run pytest
```

测试套件使用本地 fake，不能替代真实 Responses 上游的回归测试。

## 配置文件与运行产物

| 路径 | 用途 | 是否提交 |
|---|---|---|
| `config.example.yaml` | 安全的配置模板 | 是 |
| `config.yaml` | 含密钥的本地配置 | 否 |
| `.litellm.generated.yaml` | 自动生成的 LiteLLM 供应商配置 | 否 |
| `config.yaml.bak` / `*.bak` | 本地配置备份 | 否 |
| `packy-bridge.service` | systemd 示例 | 是 |

## 项目结构

```text
src/packy_bridge/
  admin.py             管理员鉴权和配置 API
  config.py            配置模型、校验与持久化
  gateway.py           带鉴权的 /v1 代理和 thinking 归一化
  litellm_runtime.py   LiteLLM 配置和子进程生命周期
  main.py              FastAPI 应用与 CLI 入口
  testing.py           WebUI 连接测试
tests/                 单元测试与网关测试
static/                WebUI 样式
config.example.yaml    配置模板
packy-bridge.service   systemd 示例
```

## 故障排查

### 应用拒绝启动

确认 `config.yaml` 中所有占位值都已替换，上游地址以 `http://` 或 `https://` 开头，至少启用了一个模型路由，并且所有必填密钥都满足配置的最小长度。

### LiteLLM 无法就绪

确认 `uv sync` 已成功完成、内部端口未被占用、上游配置有效。应用运行时，管理状态 API 和 `/health` 会提供最近一次运行时错误。

### Claude Code 收到 HTTP 401

请使用 `gateway.api_keys` 中的值，而不是上游 API Key 或 `litellm.master_key`。网关同时接受 `x-api-key` 与 `Authorization: Bearer` 两种鉴权方式。

### 请求成功但没有内容

改用 `stream: true` 重试。如果流式正常，通常说明上游存在非流式 Responses 兼容问题。如果流式也为空，请检查模型路由、供应商授权，以及 LiteLLM/上游日志。

### 工具调用在上游失败

先验证纯流式文本，再在不强制 `tool_choice` 的情况下测试工具调用。确认所选模型能够完成完整工具调用，并正确处理下一轮 `tool_result`。

## 许可证

本项目采用 [MIT License](LICENSE) 开源。
