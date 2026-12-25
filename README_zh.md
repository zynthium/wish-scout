# wish-scout

**面向 AI 编程智能体的编码前多渠道广谱侦察、四维健康度体检、可插拔侧车判别与五路决策卡 Skill。**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Agent Skills Spec](https://img.shields.io/badge/Agent%20Skills-SKILL.md-green.svg)](skills/wish-scout/SKILL.md)
[![Version](https://img.shields.io/badge/version-v1.1.0-orange.svg)](CHANGELOG.md)

[English](README.md) | 简体中文

---

## 为什么需要 `wish-scout`？

`wish-scout` 定位为一个**极薄提示词 + 强工程并发雷达**的编码前侦察组件，与 `grill-me` / `superpowers` / `gstack` / `/to-spec` 无缝配合、互不抢占职责：

1. **零第三方依赖 Python 3.9+ 并发 CLI**（[`skills/wish-scout/cli/scout.py`](skills/wish-scout/cli/scout.py)）：仅用 Python 标准库，跨平台免 `jq`/Bash 依赖；原始抓包与草稿默认隔离在系统临时目录，绝不污染用户业务仓库。
2. **30 个精简 CLI 独立渠道（`G0–G5`）× 两相分离（`discover`/`verify`）× 三档深度（`D1 / D2 / D3`）**：
   - **`G0` 本地与私有资产**：安全转义 `rg` / `git grep` 查当前仓（授权后 `--include-history` 可查 `.scout/`）；私有知识库 `private_kb` 支持多目录 `SCOUT_PRIVATE_KB_DIRS`，必须显式 `--enable-private`。
   - **`G1` 开源代码与包生态**：`gh-evergreen`、`gh-nextgen`、`gh-topics`（支持 `--topics` / `--seed-repos`）、按需 `awesome-list` 与 `awesome-diff`（近期提交新增线索）、`npm`、`crates`、`ecosystems`（`verify`）。
   - **`G2` 产品平替与行业趋势**：`selfh.st` 目录、`Show HN`（支持 `--hn-sort`）、按需且支持关键词过滤的 `lobsters`。
   - **`G3` AI / MCP / Skill / 模型生态**：拆分独立 ID 支持同批并发——官方 `mcp-registry`（`version=latest`）、免 Key `clawhub`、`hf-models`、`hf-datasets`、`hf-spaces`（按需）、`hf-papers`（默认 `/api/papers/search` 全库检索，日期查 `daily_papers`）、`modelscope-models`、`modelscope-datasets`、`modelscope-mcp`。
   - **`G4` 社区排雷与供应链体检（`verify` / `D2–D3`）**：多仓 `gh-pitfalls`（`--pitfall-state all|open|closed`）、按候选名并发且自动加负面词/去引文的 `hn-pitfalls`、`gh-inspect`（四维健康度与根清单）、多包 `deps`（`deps.dev v3 + ecosyste.ms + OSV.dev`）、`scorecard`、`eol`。
   - **`G5` 文档与学术预印本**：`arxiv`（`discover`，长词零命中自动放宽）、`context7` v2（`verify`，独立 `docs` 桶，可选 `CONTEXT7_API_KEY`）。
   - **按需扩展配方层（[`skills/wish-scout/references/channel-recipes.md`](skills/wish-scout/references/channel-recipes.md)）**：付费搜索/读页（`Exa`/`Tavily`/`Brave`/`Jina Reader`/`Firecrawl`，同槽位互斥）、容器/系统包源（`Docker Hub`/`GHCR`/`Homebrew`/`Winget`）、`/llms.txt`、`DeepWiki MCP`、`Grep.app MCP`、平替雷达（`OpenAlternative`/`CNCF Landscape`/`ThoughtWorks Tech Radar`/`Star History`/`Product Hunt`/`AIToolnet`）、论坛（`Reddit`/`V2EX`/工程博客）、榜单评测（`SWE-bench`/`LMArena`/`Artificial Analysis`/`TechEmpower`/`ClickBench`）与官方标准（`IETF RFC`/`W3C`/`TC39`/`PEP`/`Rust RFCs`/`OpenAPI`/`MCP`/`agentskills.io`）。
3. **动态路由、内置优先顺序与静默私有源门禁**：
   - 遵循**标准库/内置能力 → 当前仓 `local_repo`（及经本轮授权的自有私有知识库 / 仓内 `.scout/`）→ 宿主自带搜索（`--host-search`）、已挂载 MCP（`--configured-mcp`）与 CLI 零 Key 渠道 → 有缺口再启用需 Key 外部配方**的顺序。
   - `plan` / `preflight`（已配侧车时自动通过 `signal_route` 校准信号与犹豫区）在 **全深度（`D1/D2/D3`）** 开跑前统一单卡合并提示：未配置侧车（除非已设 `channel-prefs --skip-sidecar-prompt`）、缺失 API Key（`Tier A`）、私有源授权（`Tier B`——**仅**在已有上下文、环境变量、已挂载知识库/笔记 MCP 或仓内非空 `.scout/` 显示存在时才提示，绝不假定所有用户均有自建知识库或扫描仓外磁盘）以及最多 4 个 `borderline_channels` 犹豫区渠道。
4. **广度优先前置降噪、全链路 Compact 与扁平 Hub-and-Leaf 编排**：
   - 内置渠道级 L0 清洗、CJK 2-gram 分词、跨渠道实体去重、Okapi **BM25 + RRF + MMR** 多样性重排、`D1` 轻量发现桶配额与 `D2/D3` 显式 `discover` 阶段 `stop_router` 短路。
   - `plan`、`preflight`、`collect`、`replay`、`inspect`（支持 `--fields`）、`ingest-external`、`verify`（附合并六态渠道披露）与 `draft-init` 均支持 `--format compact`（支持环境变量 `SCOUT_DEFAULT_FORMAT=compact` 及 `recipe --sections <编号...>` 局部拉取配方；完整 JSON 保留在临时归档）。
   - `SKILL.md` 采用**扁平 Hub-and-Leaf（方案 B）**：主模型负责蒸馏、shortlist 筛选与最终裁决；极速廉价档只读 Leaf Worker 承接外部 MCP/网页抓取（直接写 `ext.json` 并执行 `ingest-external`）、既定参数补采与 `D3` 清单核对（受 ≤20 行微任务单与禁止下放项约束）；`D3` 核心源码审计交由中档编码档并行执行。
5. **可插拔多协议侧车与五路决策卡**（首选 **`typesafe` Jev System One**，兼容 `openai` / `anthropic` / `custom`；兼容协议请选用非推理/关闭长思考 CoT 的小模型）：支持可选 `signal_route`、正则前置过滤的 P0 防注入隔离、分桶重排、`verify` 阶段 `pitfall_triage`（`BLOCKER / WORKAROUND / STALE_OR_FIXED / QUESTION`）、早停缺口路由与论断/硬约束矩阵核验，并在三种协议下均累计 `usage` token；严格披露六态并在输出 `ADOPT / COMPOSE / ADAPT / BUILD / PIVOT-KILL` 后停等人工拍板。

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

# 紧凑规划、局部拉取配方、生成草稿骨架或永久关闭不需要的 Key 渠道
python3 skills/wish-scout/cli/scout.py plan --format compact --goal "MCP search" --query "mcp search" --intent ai_agent --depth D2 --host-search
python3 skills/wish-scout/cli/scout.py recipe --sections 1 9
python3 skills/wish-scout/cli/scout.py channel-prefs --disable product-hunt tavily
```

---

## 仓库自检

完整决策卡示例见 [`examples/decision-card.example.md`](examples/decision-card.example.md)。

```bash
./tests/validate.sh
```
