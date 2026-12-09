# 五路决策卡（Decision Card）

- **任务目标**：<一句话结果描述，不含预设手段>
- **调研深度**：`D1 极速摸底` / `D2 标准选型` / `D3 源码级深挖`
- **侧车判别模式**：`decision_model (<protocol>/<model>)` 或 `fallback (<启发式/规则降级原因>)`
- **建议裁决**：`ADOPT` / `COMPOSE` / `ADAPT` / `BUILD` / `PIVOT-KILL`
  - `ADOPT`：直接采用单一现成方案（开源/内部模块/官方 API/托管服务）
  - `COMPOSE`：组合 2–4 个专精组件 + 薄胶水（注明 `[Infra]` 常青底座 vs `[Workflow]` 灵活层及拼装边界）
  - `ADAPT`：依托单一开源或存量底座做局部扩展/插件
  - `BUILD`：经同范围总成本与硬约束论证的最小定制开发（复用通用底座）
  - `PIVOT-KILL`：原思路存在 X-Y 问题、硬约束冲突或运维税过高，建议重定义或终止
- **推荐对象 / 组合方案**：`<名称与 URL / 组件边界>`（版本/Commit：`<tag/sha>`）
- **渠道覆盖与六态披露**：
  - 已命中（`found`）：`<channel(count), ...>`
  - 确认零命中 / 缺页（`confirmed-zero` / `none-found`）：`<列出>`
  - 用户主动排除 / 深度跳过 / Opt-in 未启用（`disabled`）：`<列出>`
  - 限流、反爬或不可用（`unavailable`）：`<列出及原因>`
  - 未授权私有源（`unauthorized`）：`<列出>`

## 1. 否决级硬约束核验
| 硬约束 | 核验状态 | 证据来源与等级 |
|---|---|---|
| <约束 1> | `PASS` / `PARTIAL` / `FAIL` / `UNVERIFIED` | `[ev_xx]`（`source_code` / `runtime_test` / `official_doc` / `community_report` / `source_metadata`） |

## 2. 关键事实、四维健康度与反面排雷
- **核心依据**：...（附 `[ev_xx]`、版本/文件定位；若为 `COMPOSE` 写清各组件分工与数据契约）
- **四维健康度（`M/A/C/D`）**：维护节奏（近期提交/Issue/PR）、采用与 Release、Bus Factor（Top1/Top3 贡献者集中度）、文档与真实依赖（`D1` 标明未运行深度体检）
- **已知坑点与退坑经验**：...（来自 `gh-pitfalls` / `hn-pitfalls`）
- **灰区 / 降级待证假设**：...

## 3. 全生命周期成本与退场条件
- **接入与运行成本**：...（`BUILD` 须给出同范围接入、运行、维护对比证据；商业服务须核查定价与条款）
- **维护与供应链风险**：...（`OSV` 锁定版本漏洞 / `Scorecard` / `EOL`；显式说明仅查直接版本、不含传递依赖树）
- **退场 / 替换条件（Exit Cost）**：...

## 4. 最便宜的证伪实验与唯一建议下一步
- **最便宜的证伪实验**：<用最低成本推翻当前结论的一次性验证方式>
- **下一步（停等人类确认）**：<单一明确动作；未经明确拍板严禁写业务代码或脚手架>

## 5. 出厂核对草稿契约（`draft.json` Schema）

仅 `D2` / `D3` 需编写 `draft.json` 并交由 `scout.py verify` 核验（`D1` 可跳过）；多轮采集时 `verify --batch` 可一次传入首轮与二轮全部 `collect_batch.json` 路径，CLI 会自动合并 `evidence_id` 与渠道状态。字段须严格符合 [`cli/schemas.py`](../cli/schemas.py) 中 `DecisionCardDraft.from_dict()` 契约：

```json
{
  "run_id": "<pass1 或主批次 run_id，必填非空字符串>",
  "verdict": "ADOPT | COMPOSE | ADAPT | BUILD | PIVOT-KILL",
  "recommended_target": "<推荐对象名或组合方案概述，必填字符串>",
  "hard_constraint_matrix": [
    {
      "constraint": "<否决级硬约束描述>",
      "status": "PASS | PARTIAL | FAIL | UNVERIFIED",
      "evidence_id": "<引用的 ev_...>"
    }
  ],
  "claims": [
    {
      "claim_id": "c_1",
      "text": "<需核验的具体事实论断>",
      "evidence_id": "<须存在于任一 --batch 文件的 items[].evidence_id>",
      "evidence_tier": "source_code | runtime_test | official_doc | community_report | source_metadata",
      "locator": "<可选定位，如 README.md / Cargo.toml / Issue#123>"
    }
  ],
  "cost_and_exit": {
    "adoption_cost": "<接入成本简述>",
    "maintenance_risk": "<维护与供应链风险简述>",
    "exit_condition": "<退场/替换边界>"
  },
  "cheapest_falsification_test": "<最便宜的证伪实验>",
  "single_next_step": "<停等人类确认后的唯一建议下一步>"
}
```
