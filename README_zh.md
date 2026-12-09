# wish-scout

**面向 AI 编程智能体的编码前多渠道广谱侦察、四维健康度体检、可插拔侧车判别与五路决策卡 Skill。**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Agent Skills Spec](https://img.shields.io/badge/Agent%20Skills-SKILL.md-green.svg)](skills/wish-scout/SKILL.md)
[![Version](https://img.shields.io/badge/version-v1.0.0-orange.svg)](CHANGELOG.md)

[English](README.md) | 简体中文

---

## 为什么需要 `wish-scout`？

`wish-scout` 定位为一个**极薄提示词 + 强工程并发雷达**的编码前侦察组件，与 `grill-me` / `superpowers` / `gstack` / `/to-spec` 无缝配合、互不抢占职责：

1. **零第三方依赖 Python 3.9+ 并发 CLI**（[`skills/wish-scout/cli/scout.py`](skills/wish-scout/cli/scout.py)）：仅用 Python 标准库，跨平台免 `jq`/Bash 依赖；原始抓包与草稿默认隔离在系统临时目录，绝不污染用户业务仓库。
2. **正交六组渠道（`G0–G5`）× 三档深度（`D1 / D2 / D3`）**：
   - **`G0` 本地与私有资产**：安全转义 `rg` / `git grep` 查当前仓；私有知识库 `private_kb` 默认关闭，必须显式 `--enable-private` 才启用。
   - **`G1` 开源代码与包生态**：GitHub 常青树 `gh-evergreen` 与新生代 `gh-nextgen`、种子扩召回 `gh-topics`、缓存型 `awesome-list`（按需启用）、`npm`、`crates`、`ecosystems`。
   - **`G2` 产品平替与行业趋势**：`selfh.st` 目录、`Show HN`。
   - **`G3` AI / Agent 生态**：官方 `MCP Registry`（强制 `version=latest`）、`Hugging Face`（`models/datasets/spaces/papers`）、`ModelScope` OpenAPI v1（`models/datasets/mcp`）。
   - **`G4` 社区排雷与供应链体检（`D2/D3`）**：支持多仓并发的 `gh-pitfalls`、`gh-inspect`（四维健康度：维护/Release/Bus Factor/文档与清单）、`hn-pitfalls`、`deps.dev v3 + ecosyste.ms + OSV.dev`、`OpenSSF Scorecard`、`endoflife.date v1`，以及按需 `lobsters`。
   - **`G5` 文档与学术前沿**：`arXiv`、`Context7 v2`（`libs/search` + `context`）。
3. **可插拔多协议侧车判别模型**（首选原生 **`typesafe` Jev System One**，同时兼容 `openai` / `anthropic` / `custom`）：执行 P0 防注入隔离、分桶重排、早停缺口路由与出厂论断核对；**连接前会先检查状态并询问用户配置协议、`api_base`、`model` 与 `api_key`**（也支持回复跳过、优雅降级为内置启发式规则）。
4. **六态诚实与五路决策卡**：严格区分 `found` / `confirmed-zero` / `none-found` / `unavailable` / `disabled` / `unauthorized`；输出 `ADOPT / COMPOSE / ADAPT / BUILD / PIVOT-KILL` 决策卡后立即停等人工拍板。

---

## 快速安装

```bash
git clone https://github.com/zynthium/wish-scout.git ~/skills/wish-scout-repo
cd ~/skills/wish-scout-repo
./install.sh --target all
```

可选指定目标目录：

```bash
./install.sh --target claude
./install.sh --target codex
./install.sh --target custom --dir ~/.antigravity/skills
```

### 可选配置

1. **GitHub API 配额（5,000 req/h）**：运行 `gh auth login` 或配置 `GITHUB_TOKEN`（凭据严格限定仅发往 `https://api.github.com/*`）。
2. **侧车判别模型（连接前若未配置会自动询问）**：详见 [`skills/wish-scout/references/sidecar-protocol.md`](skills/wish-scout/references/sidecar-protocol.md)：

```bash
python3 skills/wish-scout/cli/scout.py sidecar-status
printf '%s' "$TYPESAFE_API_KEY" | python3 skills/wish-scout/cli/scout.py sidecar-configure \
  --protocol typesafe \
  --api-base https://api.typesafe.ai/v1 \
  --model jev-latest \
  --api-key-stdin \
  --test
```

---

## 仓库自检

完整决策卡示例见 [`examples/decision-card.example.md`](examples/decision-card.example.md)。

```bash
./tests/validate.sh
```
