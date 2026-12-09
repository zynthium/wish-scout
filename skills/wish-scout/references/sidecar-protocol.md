# 侧车判别模型配置与多协议接口规范

`wish-scout` 支持长期接入外部侧车判别模型，首选原生 **TypeSafe AI Jev（System One）**，同时兼容 `openai`、`anthropic` 与 `custom` 协议，用于 P0 安全筛查、分桶重排、早停缺口路由与出厂论断核对。未配置、用户跳过或请求失败时自动优雅降级为内置正则/词面启发式规则。

## 1. 支持的协议

| 协议 | 请求端点解析 | 认证与请求形态 | 必需 / 默认字段 |
|---|---|---|---|
| `typesafe`（推荐，Jev） | `{api_base}/systemone`（默认 `https://api.typesafe.ai/v1/systemone`；若含 `openrouter.../alpha` 补 `/decisions`；已含 `/systemone` 或 `/decisions` 原样使用） | `Authorization: Bearer <api_key>`；原生发送 `{model, state, questions}`（5 条分块、有限并发 `max_workers=4`、默认超时 `15.0s`，支持 `noul` / `choice` 原语；超 30KB 附 `TypeSafe-Danger-Zone-Long-Context: true`） | `protocol=typesafe`；`api_base` 默认 `https://api.typesafe.ai/v1`，`model` 默认 `jev-latest` |
| `openai` | `{api_base}/chat/completions`（若已以 `/chat/completions` 结尾则原样使用） | `Authorization: Bearer <api_key>`（本地无鉴权网关可留空） | `protocol`, `api_base`, `model` |
| `anthropic` | `{api_base}/v1/messages`（若已以 `/v1` 结尾则拼 `/messages`，`/messages` 则原样） | `x-api-key: <api_key>` + `anthropic-version: 2023-06-01` | `protocol`, `api_base`, `model` |
| `custom` | 直接 `POST {api_base}` | `Authorization: Bearer <api_key>`（可选），发送 `{"task", "payload"}` | `protocol`, `api_base` |

**端点与模型选型边界**：远程端点强制要求 `https://`（仅 `localhost` / `127.0.0.1` / `::1` 等回环地址允许 `http://`），禁止在 URL 中嵌入凭据，跨源重定向自动剥离认证头并阻止 HTTPS→HTTP 降级。若采用 `openai` / `anthropic` 协议，**务必选用非推理或已关闭长思考（CoT）的小模型**（勿配置带隐藏长 CoT 的推理模型，否则分块请求会悄悄消耗大量 thinking tokens 并易触发 `15.0s` 超时降级）。`typesafe` / `openai` / `anthropic` 三种协议均已使用紧凑 JSON 序列化并累计 `usage` token 统计。

## 2. 配置方式（优先使用安全方式，绝不在 CLI/报告中泄露明文 Key）

### 方式 A：环境变量（优先级高于配置文件，适合 CI 与临时会话）
```bash
# TypeSafe AI Jev（设置 TYPESAFE_API_KEY 即可自动识别为 typesafe + jev-latest）
export TYPESAFE_API_KEY="jv_live_..."
# 可选覆盖：
# export SCOUT_DECISION_PROTOCOL="typesafe"
# export SCOUT_DECISION_API_BASE="https://api.typesafe.ai/v1"
# export SCOUT_DECISION_MODEL="jev-latest"

# OpenAI / Anthropic / Custom 示例：
# export SCOUT_DECISION_PROTOCOL="openai"
# export SCOUT_DECISION_API_BASE="https://api.openai.com/v1"
# export SCOUT_DECISION_MODEL="gpt-4o-mini"
# export SCOUT_DECISION_API_KEY="sk-..."
# export SCOUT_DECISION_TIMEOUT="15.0"
```
*(亦支持 `SCOUT_DECISION_API_URL` 别名：若 URL 指向 TypeSafe/SystemOne/OpenRouter Decisions 自动识别为 `typesafe`，否则默认 `custom`。)*

### 方式 B：持久化到用户配置目录（`~/.config/wish-scout/sidecar.json`，权限 `0600`）
```bash
# 查看脱敏配置状态
python3 <skill-dir>/cli/scout.py sidecar-status

# 配置 TypeSafe AI Jev（通过 stdin 或 --api-key-file 安全传入密钥并立即连通性测试）
printf '%s' "$TYPESAFE_API_KEY" | python3 <skill-dir>/cli/scout.py sidecar-configure \
  --protocol typesafe \
  --api-base https://api.typesafe.ai/v1 \
  --model jev-latest \
  --api-key-stdin \
  --test

# 或使用密钥文件（例如 T3 Code secret delivery file）
python3 <skill-dir>/cli/scout.py sidecar-configure \
  --protocol typesafe \
  --api-key-file /path/to/key_file \
  --test

# 仅测试当前配置连通性
python3 <skill-dir>/cli/scout.py sidecar-ping

# 清除本地保存的配置
python3 <skill-dir>/cli/scout.py sidecar-configure --clear
```

## 3. 中间件任务映射

- **`typesafe` 协议**：
  1. `ping` -> 单题 `noul`（`is_health_check`）连通性探针。
  2. `signal_route` -> `plan` 未传显式 `--signals` 时对候选发现信号并发打 `noul` 分（尊重否定词；`>=0.70` 核心 / `0.40–0.70` 犹豫区 / `<0.40` 跳过）。
  3. `safety_screen_batch` -> 先执行确定性正则硬拦截与 L0 模板剥离，再仅对存活**外网**条目执行 5 条分块 `choice`（`SAFE | SUSPICIOUS_STRIPPED | INJECTION`）；`local_repo`/`private_kb` 不外发检测。
  4. `rerank_batch` -> 按桶预筛后（每桶送检上限 `max(quota*2, 8)`，`discover` 阶段摘录上限收紧至 500 字符，`private_kb` 不外发非回环侧车）5 条分块双 `noul`（`rel__<slug>` + `conf__<slug>`，若 `hard_constraints` 为空则省略 `conf__*`），校准得分 `rel * (1 - 0.5 * conf)`。
  5. `pitfall_triage` -> 仅在 `--phase verify` 且 `pitfalls` 非空时执行 5 条分块 `choice`（`BLOCKER | WORKAROUND | STALE_OR_FIXED | QUESTION`）；`compact` 输出置顶前两类并折叠后两类（保留 ID 供 `inspect`）。
  6. `stop_router` -> 4 题并行 `noul`（`sufficient` / `need_pitfalls` / `need_supply_chain` / `need_source_code`）；`D1` 及显式 `D2/D3` `--phase discover`（无高分本地源码命中时）确定性短路，不发冗余请求。
  7. `claim_verify_batch` -> 5 条分块 `choice`（`SUPPORTED | CONTRADICTED | UNMENTIONED`），对 `metrics` 做紧凑裁剪避免超长分片。
- **`openai` / `anthropic` / `custom` 协议**：发送/返回对应 JSON 契约（`results` / `scores` / `decision`+`named_gaps` / `verifications`）；`openai`/`anthropic` 超过 15 条自动分块并发（含 `pitfall_triage`），单块异常仅局部降级并保留已成功分块结果。
