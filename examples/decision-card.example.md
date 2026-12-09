# 五路决策卡（Decision Card 示例）

- **任务目标**：单机部署的技术文章与播客抓取、本地全文混合检索并暴露给 MCP 客户端的个人知识工作台
- **调研深度**：`D2 标准选型`
- **侧车判别模式**：`decision_model (typesafe/jev-1.14.0)`（累计 `input_tokens: 2,840`, `output_tokens: 410`）
- **建议裁决**：`COMPOSE`
  - 组合 3 个专精常青组件 + 极薄胶水脚本，不引入重型全能框架或分布式向量集群：
    - `[Infra]` 底层检索存储：`SQLite FTS5`（内置）+ 轻量向量扩展（常青优先）
    - `[Workflow]` 采集与 MCP 胶水：`yt-dlp`（音视频抽取）+ `trafilatura`（正文抽取）+ 官方 MCP SDK 薄服务端（约 150 行胶水）
- **推荐对象 / 组合方案**：
  - `yt-dlp/yt-dlp`（[GitHub](https://github.com/yt-dlp/yt-dlp)，`2026.12.01`）
  - `adbar/trafilatura`（[GitHub](https://github.com/adbar/trafilatura)，`v2.0.0`）
  - `SQLite 3.46+ FTS5`（标准库内置）
- **渠道覆盖与六态披露**：
  - 已命中（`found`）：`gh-evergreen(10)`、`gh-nextgen(8)`、`mcp-registry(4)`、`gh-inspect(2)`、`gh-pitfalls(14)`、`hn-pitfalls(6)`、`deps(2)`、`scorecard(2)`
  - 确认零命中 / 缺页（`confirmed-zero` / `none-found`）：`local_repo(confirmed-zero)`、`gh-topics(confirmed-zero)`、`eol(confirmed-zero)`
  - 用户主动排除 / 深度跳过 / Opt-in 未启用（`disabled`）：`crates` / `npm`（按 `--stack python` 过滤）、`awesome-list` / `awesome-diff` / `lobsters`（`opt_in` 未启用）、`G5`（按 `selfhost_app, code_lib, mcp_tool` 信号未启用）
  - 限流、反爬或不可用（`unavailable`）：无
  - 未授权私有源（`unauthorized`）：`private_kb`（`requires_explicit_enable_private`，本轮按默认关闭）

## 1. 否决级硬约束核验
| 硬约束 | 核验状态 | 证据来源与等级 |
|---|---|---|
| 单机 Linux 部署，无常驻外部向量库/消息队列 | `PASS` | `[ev_inspect_adbar_trafilatura]` / `[ev_gh_evergreen_1]`（`source_code`：manifest 无外部守护进程依赖；SQLite 为单文件内置库） |
| 峰值内存 ≤ 1 GB（不含本地大模型推理） | `PARTIAL` | `[ev_pitfall_yt_dlp_2]`（`community_report`：长播客并发转码峰值需限流并发数为 1，待 Spike 实测） |
| 开源许可兼容个人/自托管商业化无关 | `PASS` | `[ev_inspect_yt_dlp]`（`Unlicense`）、`[ev_inspect_adbar_trafilatura]`（`Apache-2.0`）（`source_code`：`pyproject.toml` / LICENSE 核验） |

## 2. 关键事实、四维健康度与反面排雷
- **核心依据**：
  - 不存在满足“网页正文 + 播客音轨 + 本地全文索引 + MCP 暴露”且运维税低的全能单一 `ADOPT` 方案；直接采用大型自托管知识库框架会引入 PostgreSQL + Redis + Celery 整套常驻税，而 `COMPOSE` 仅需 SQLite 单文件与 ~150 行 Python 胶水。
  - 组合边界：`ingest` 脚本调用 `trafilatura` / `yt-dlp` 落盘标准化 Markdown 与元数据至 SQLite `FTS5`，MCP 服务端仅暴露只读 `search` 与 `fetch_doc` 两个工具。
- **四维健康度（`M/A/C/D`）**：
  - `yt-dlp/yt-dlp`：维护极活跃（日更发布）、Bus Factor 极低集中度（Top-1 < 25%，Top-10 贡献者均衡）、文档与测试目录完备。
  - `adbar/trafilatura`：近期持续有发布与提交、`tests/` 与 `docs/` 完整；`Scorecard = 6.8/10`（`Maintained=10/10`、`Vulnerabilities=10/10`）。
- **已知坑点与退坑经验**：
  - `gh-pitfalls` 显示 `yt-dlp` 依赖站点的提取规则会随目标站改版高频失效，**必须保留自动升级渠道与失败重试队列**；
  - `hn-pitfalls` 指出全量播客本地 Whisper 转写易占满 CPU/内存，建议一期优先拉取自带字幕/RSS 描述，仅对无字幕音频触发转写。
- **灰区 / 降级待证假设**：
  - “`yt-dlp` + `trafilatura` + SQLite FTS5 在 1 万篇文章规模下的并发内存峰值”尚属待实测假设，纳入下节证伪实验。

## 3. 全生命周期成本与退场条件
- **接入与运行成本**：接入仅需编写约 150 行 Python 同步脚本 + 1 个 SQLite schema + 1 个轻量 MCP Server；零外部数据库与后台守护进程运维税。
- **维护与供应链风险**：
  - `deps.dev v3` + `OSV.dev` 对 `trafilatura@2.0.0` 直接版本检出 `0` 已知漏洞（显式声明：未包含传递依赖树扫描）；
  - `yt-dlp` 需随上游月度/周度更新以应对网站解析变更。
- **退场 / 替换条件（Exit Cost）**：
  - 所有抓取结果以标准化 Markdown + SQLite 表结构独立存储，任意抽取器（`trafilatura` / `yt-dlp`）或下游 MCP 协议均可单独替换，数据迁移成本接近零。

## 4. 最便宜的证伪实验与唯一建议下一步
- **最便宜的证伪实验**：在临时沙箱用 20 篇典型网页 + 2 个 1 小时播客单线程跑通抽取并写入 SQLite `FTS5`，用 `/usr/bin/time -v` 实测峰值 RSS 是否稳定低于 512 MB、中文检索召回是否满足预期。
- **下一步（停等人类确认）**：请确认是否按此 `COMPOSE` 组合方案拍板；确认后先运行上述 15 分钟吞吐与内存探针，再进入正式胶水代码开发。
