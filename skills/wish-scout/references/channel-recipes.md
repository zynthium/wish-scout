# 扩展渠道与 MCP 检索配方（按需阅读对应章节）

> **使用规则**：不要在 Step 0 全量加载本文件；仅按 `scout.py plan` 返回的 `recipe_sections_to_load` 阅读已启用章节。所有带 **`[KEY]`** 标记的直连入口须经 `scout.py preflight` 在开跑前向用户确认**配置 / 本次放弃 / 永久放弃（`channel-prefs --disable <id>`）**。

## 0. 私有知识库与内置基线
- **多用户静默感知原则**：不要假定用户一定拥有自建知识库或某种固定形态，也不要扫描 `$HOME` 等仓外目录；仅当已有上下文/记忆、环境变量、仓内非空 `.scout/` 或已挂载的笔记/Wiki/知识库 MCP 显示存在时，才在 Step 0 合并确认卡中按该用户的实际类型询问是否本轮授权优先检索，无迹象则静默跳过。
- **当前仓 / CodeGraph**：若业务仓存在 `.codegraph/`，先用 CodeGraph 查符号/调用链，再配合 `local_repo`；不要导出整仓。
- **标准库基线**（`stdlib-baseline`，免 Key）：外搜前先核对目标语言标准库、现有数据库扩展（如 SQLite FTS5 / PostgreSQL `pg_trgm`）或云原生内置能力，避免重复造轮子或过度引入依赖。
- **自有私有知识库 / 组织内仓 / 历史 `.scout/`**（`[PRIVATE]`）：类型不限（本地文档、个人笔记/收藏库、团队 Wiki、内部仓等），仅用户明确授权后启用。多本地目录设 `SCOUT_PRIVATE_KB_DIRS`（以 `:` / `;` 分隔）并传 `--enable-private`；检索当前仓历史 `.scout/` 需显式传 `--include-history` 并注明结论日期。
- **笔记 / Wiki / 知识库 MCP**（`notes-mcp`，`[PRIVATE]`，如 Obsidian / Logseq / Notion / Confluence / Linear / 飞书等）：即使已挂载也须经本轮明确授权后再查；先查元信息/标题再读目标页；未连接记 `disabled`，未授权记 `unauthorized`。

## 1. 语义搜索与读页（同槽位互斥，不重复调多家）
- **搜索商槽位（`web_search`）**：若宿主自带 Web 搜索或已配妥任一家，**不再**提示配置其余几家：
  - **Exa**（`exa`）：托管 MCP `https://mcp.exa.ai/mcp`（可限额匿名尝试，优先 `query` + `objective`，`numResults=3..5`）；若走 REST API 须 `EXA_API_KEY`，**务必仅开 `contents: { highlights: true }`（勿同时要 `text` 与 `highlights`）**。
  - **Tavily**（`tavily`，`[KEY: TAVILY_API_KEY]`）：缺 Key 时提示配置、放弃或切 Exa / 宿主搜索。
  - **Brave Search**（`brave`，`[KEY: BRAVE_API_KEY]`）：同上互斥。
- **读页槽位（`page_reader`）**：已知 URL 才读页，优先原生 Markdown / 锚点章节：
  - **Jina Reader**（`jina-reader`，可选 `JINA_API_KEY`）：`https://r.jina.ai/<url>`；单页实测仍可达 48 KB，完整正文落临时文件后只抽取命中段落回传。
  - **Firecrawl**（`firecrawl`，`[KEY: FIRECRAWL_API_KEY]`，自托管除外）：与 Jina Reader 互斥。

## 2. GitHub 生态扩展
- **Awesome 元入口**（`awesome-meta`，可选 `GITHUB_TOKEN`）：先在 `sindresorhus/awesome` 或 `bayandin/awesome-awesomeness` 定位垂直清单，再传 `--awesome-repos <owner/repo>` 跑 `awesome-list` / `awesome-diff`（不要把整份总目录喂进上下文）。
- **GitHub Code Search**（`gh-code-search`，`[KEY: GITHUB_TOKEN]`）：`/search/code` 强制鉴权；无 Token 时降级 `Grep.app MCP`。
- **GitHub Discussions**（`gh-discussions`，`[KEY: GITHUB_TOKEN]`）：GraphQL API 强制鉴权；无 Token 时降级宿主 `site:github.com/<owner>/<repo>/discussions`。

## 3. AI / MCP / Skill / 模型补充
- 主检索已内置于 CLI `G3`：`mcp-registry`、`clawhub`、`hf-models`、`hf-datasets`、`hf-spaces`、`hf-papers`（全库检索；日期 `YYYY-MM-DD` 查每日精选）、`modelscope-models`、`modelscope-datasets`、`modelscope-mcp`。
- 门控 HF 资源可选 `HF_TOKEN`。仅当 `G3` 存在缺口时，用宿主站内搜索补充 `Glama / PulseMCP / Smithery / SkillsMP / skills.sh`，所有候选均须回源仓库核验，检索阶段不安装任何 Skill。

## 4. 容器与系统包源（仅核验发布与元信息，不拉取/执行）
- **Docker Hub**（`docker-hub`，可选 `DOCKER_TOKEN` 提额）：查 publisher、tag/digest、CPU 架构与更新时间。
- **GHCR**（`ghcr`，公开无 Key / 私有 `[KEY: GITHUB_TOKEN]`）：公开镜像首次 HTTP 401 为标准 OCI 匿名 Bearer 挑战，不是停服或缺 Key。
- **Homebrew**（`homebrew`，免 Key）：查 `https://formulae.brew.sh/api/formula/<name>.json` 或 `cask/<name>.json`。
- **Winget**（`winget`，可选 `GITHUB_TOKEN`）：定位 `microsoft/winget-pkgs` 对应 manifest 核验版本与安装器来源。

## 5. 实时文档与源码审讯
- **官网 `/llms.txt`**（`llms-txt`，免 Key）：将其视为导航索引，定位具体子页后再读；**切勿默认整份下载 `llms-full.txt`**。
- **DeepWiki MCP**（`deepwiki`，`https://mcp.deepwiki.com/mcp`，免密端点可能随服务策略变更）：`ask_wiki_question` 限定单仓单问题并要求附源码路径；**结论仅记为 `community_report`/待复核推断，关键断言必须回源码核实**。
- **Grep.app MCP**（`grep-app`，`https://mcp.grep.app`）：用于字面代码定位；先限 `repo/path`，零命中放宽 `path`，“未索引”不等于无实现。
- **Context7 MCP**（`https://mcp.context7.com/mcp`）：若已挂载可直接 `query-docs`；CLI REST 同步支持可选 `CONTEXT7_API_KEY`。

## 6. 聚合站、平替与雷达（目录/营销页不作决定性证据）
- **OpenAlternative**（`openalternative`，免 Key）：原始 HTML ~1 MB，先提取项目名与 repo 链接，回 GitHub 核验许可。
- **CNCF Landscape**（`cncf-landscape`，免 Key）：官方 YAML ~1.17 MB，下载到临时目录后仅投影 `name / repo / license / category`。
- **ThoughtWorks Tech Radar**（`thoughtworks-radar`，免 Key）：记录条目 `ring` 与 `edition` 日期。
- **Star History**（`star-history`，免 Key / 受 GitHub 限流）：仅用于核查增长拐点或异常刷星，不作首轮发现源。
- **Product Hunt**（`product-hunt`，`[KEY: PRODUCTHUNT_TOKEN]`）：API v2 须 Token；直连网页易 403，缺 Key 时提示配置、放弃或降级 `site:producthunt.com`。
- **AIToolnet**（`aitoolnet`，免 Key / 易 403）：直连 403 即停重试，降级 `site:aitoolnet.com` 作低权重灵感。

## 7. 技术论坛与工程博客
- **Reddit**（`reddit`，免 Key）：优先宿主 `site:reddit.com <候选名> <issue|alternative|experience>`（若改走 Reddit 官方 API 须 OAuth，开跑前确认）。
- **V2EX**（`v2ex`，免 Key）：优先宿主 `site:v2ex.com <候选名或中文类目词>`（直连 API v2 须 `V2EX_TOKEN`）。
- **工程博客**（`eng-blogs`，免 Key）：搜索一手事故复盘与迁移文章，记录日期与适用版本；二手搬运不重复计独立证据。

## 8. 学术、评测与官方标准
- **SWE-bench**（`swe-bench`）：固定具体分集（Verified / Pro 等）、日期、模型与预算口径。
- **LMArena（HF）**（`lmarena`，可选 `HF_TOKEN`）：固定 HF 数据集 snapshot；人类偏好不替代目标任务实测。
- **Artificial Analysis**（`artificial-analysis`，`[KEY: ARTIFICIAL_ANALYSIS_API_KEY]`）：官方 API 须 Key；网页壳 ~1 MB，缺 Key 时提示配置、放弃或降级 `site:artificialanalysis.ai`。
- **TechEmpower / ClickBench**（`techempower` / `clickbench`）：HTTP 200 常为动态 JS 壳，改查官方 GitHub 仓库结果 JSON 并注明 round / 硬件 / 查询配置。
- **官方标准**（`specs-standards`）：`IETF RFC` / `W3C` / `TC39` / `PEP` / `Rust RFCs` / `OpenAPI` / `MCP Spec` / `agentskills.io Spec`——必须标注编号、状态（Draft vs Accepted/Final）与具体版本条款。

## 9. 外部结果入批契约（打通 `verify` 闭环）
将上述渠道挑出的高信号条目录入 `<temp_dir>/ext.json` 后运行 `scout.py ingest-external`（自动 L0 清洗 + 防注入隔离并分配 `ev_ext_*`）：
```json
[
  {
    "channel": "exa",
    "bucket": "alternative",
    "title": "Candidate or Article Title",
    "source_url": "https://example.com/post",
    "version_or_commit": "2026-12",
    "evidence_tier": "community_report",
    "content_excerpt": "Verbatim key highlight or benchmark excerpt with scope/date."
  }
]
```
