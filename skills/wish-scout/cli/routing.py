"""Channel group (G0-G5), multi-label signal routing, hesitation-zone planner, and credential preflight."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Any

from cli.schemas import ChannelRunMeta, ChannelStatus, DepthLevel

VALID_SIGNALS: tuple[str, ...] = (
    "code_lib",
    "selfhost_app",
    "mcp_tool",
    "agent_skill",
    "model_weights",
    "dataset",
    "academic_sota",
    "web_search",
    "page_read",
    "zh_ecosystem",
    "code_search",
    "private_assets",
    "containers",
    "benchmarks",
    "standards",
)


@dataclass(frozen=True)
class ChannelDef:
    id: str
    group: str
    privacy: str = "public"  # local | private | public
    phase: str = "discover"  # discover | verify
    deep_only: bool = False
    opt_in: bool = False
    stacks: tuple[str, ...] = ()
    signals: tuple[str, ...] = ()
    auth: str = "none"  # none | optional | required | private
    env_vars: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecipeChannelDef:
    id: str
    category: int
    recipe_section: str
    mode: str  # MCP | MODEL_DRIVEN | HYBRID
    auth: str  # none | optional | required | private
    env_vars: tuple[str, ...] = ()
    mcp_name: str = ""
    mutex_group: str = ""
    signals: tuple[str, ...] = ()
    fallback: str = ""
    note: str = ""
    default_borderline: bool = False


CHANNEL_CATALOG: tuple[ChannelDef, ...] = (
    # G0: Local & Private Assets
    ChannelDef("local_repo", "G0", privacy="local", phase="discover"),
    ChannelDef("private_kb", "G0", privacy="private", phase="discover", auth="private", env_vars=("SCOUT_PRIVATE_KB_DIRS", "SCOUT_PRIVATE_KB_DIR"), signals=("private_assets",)),
    # G1: Open Source & Package Ecosystem
    ChannelDef("gh-evergreen", "G1", phase="discover", auth="optional", env_vars=("GITHUB_TOKEN", "GH_TOKEN"), signals=("code_lib", "selfhost_app", "mcp_tool", "agent_skill")),
    ChannelDef("gh-nextgen", "G1", phase="discover", auth="optional", env_vars=("GITHUB_TOKEN", "GH_TOKEN"), signals=("code_lib", "selfhost_app", "mcp_tool", "agent_skill")),
    ChannelDef("gh-topics", "G1", phase="discover", auth="optional", env_vars=("GITHUB_TOKEN", "GH_TOKEN"), signals=("code_lib", "selfhost_app")),
    ChannelDef("awesome-list", "G1", phase="discover", opt_in=True, auth="optional", env_vars=("GITHUB_TOKEN", "GH_TOKEN"), signals=("code_lib", "selfhost_app")),
    ChannelDef("awesome-diff", "G1", phase="discover", opt_in=True, auth="optional", env_vars=("GITHUB_TOKEN", "GH_TOKEN"), signals=("code_lib", "selfhost_app")),
    ChannelDef("npm", "G1", phase="discover", stacks=("js", "ts", "node", "javascript", "typescript"), signals=("code_lib",)),
    ChannelDef("crates", "G1", phase="discover", stacks=("rust", "cargo"), signals=("code_lib",)),
    ChannelDef("ecosystems", "G1", phase="verify", signals=("code_lib",)),
    # G2: Product Alternatives & Community Trends
    ChannelDef("selfhst", "G2", phase="discover", signals=("selfhost_app",)),
    ChannelDef("hn-show", "G2", phase="discover", signals=("selfhost_app",)),
    ChannelDef("lobsters", "G2", phase="discover", opt_in=True, signals=("code_lib", "selfhost_app")),
    # G3: AI / MCP / Skill / Model Ecosystem
    ChannelDef("mcp-registry", "G3", phase="discover", signals=("mcp_tool",)),
    ChannelDef("clawhub", "G3", phase="discover", signals=("agent_skill",)),
    ChannelDef("hf-models", "G3", phase="discover", auth="optional", env_vars=("HF_TOKEN",), signals=("model_weights",)),
    ChannelDef("hf-datasets", "G3", phase="discover", auth="optional", env_vars=("HF_TOKEN",), signals=("dataset",)),
    ChannelDef("hf-spaces", "G3", phase="discover", opt_in=True, auth="optional", env_vars=("HF_TOKEN",), signals=("model_weights", "selfhost_app")),
    ChannelDef("hf-papers", "G3", phase="discover", signals=("academic_sota",)),
    ChannelDef("modelscope-models", "G3", phase="discover", signals=("model_weights", "zh_ecosystem")),
    ChannelDef("modelscope-datasets", "G3", phase="discover", signals=("dataset", "zh_ecosystem")),
    ChannelDef("modelscope-mcp", "G3", phase="discover", signals=("mcp_tool", "zh_ecosystem")),
    # G4: Pitfalls & Supply-Chain Health (targeted verification phase)
    ChannelDef("gh-pitfalls", "G4", phase="verify", deep_only=True, auth="optional", env_vars=("GITHUB_TOKEN", "GH_TOKEN")),
    ChannelDef("hn-pitfalls", "G4", phase="verify", deep_only=True),
    ChannelDef("gh-inspect", "G4", phase="verify", deep_only=True, auth="optional", env_vars=("GITHUB_TOKEN", "GH_TOKEN")),
    ChannelDef("deps", "G4", phase="verify", deep_only=True),
    ChannelDef("scorecard", "G4", phase="verify", deep_only=True),
    ChannelDef("eol", "G4", phase="verify", deep_only=True),
    # G5: Docs & Academic Preprints
    ChannelDef("arxiv", "G5", phase="discover", signals=("academic_sota",)),
    ChannelDef("context7", "G5", phase="verify", auth="optional", env_vars=("CONTEXT7_API_KEY",)),
)

CHANNEL_ALIASES: dict[str, str] = {
    "hf": "hf-models",
    "modelscope": "modelscope-models",
    "github-topics": "gh-topics",
    "awesome": "awesome-list",
    "hf_models": "hf-models",
    "hf_datasets": "hf-datasets",
    "hf_spaces": "hf-spaces",
    "hf_papers": "hf-papers",
    "modelscope_models": "modelscope-models",
    "modelscope_datasets": "modelscope-datasets",
    "modelscope_mcp": "modelscope-mcp",
}

RECIPE_CHANNELS: tuple[RecipeChannelDef, ...] = (
    # Cat 0
    RecipeChannelDef("stdlib-baseline", 0, "0. 私有知识库与内置基线", "MODEL_DRIVEN", "none", signals=("code_lib",), note="外搜前先核对语言标准库/DB扩展/云原生内置能力"),
    RecipeChannelDef("history-scout", 0, "0. 私有知识库与内置基线", "HYBRID", "private", signals=("private_assets",), fallback="跳过历史 .scout/", note="传 --include-history 显式授权后检索"),
    RecipeChannelDef("notes-mcp", 0, "0. 私有知识库与内置基线", "MCP", "private", mcp_name="notes", signals=("private_assets",), fallback="跳过 Notion/Confluence/Linear/Obsidian MCP"),
    # Cat 1 (mutually exclusive search & page-read slots)
    RecipeChannelDef("exa", 1, "1. 语义搜索与读页", "MCP", "optional", env_vars=("EXA_API_KEY",), mcp_name="exa", mutex_group="web_search", signals=("web_search",), fallback="改用宿主 Web 搜索", note="托管 MCP 可免密限额调用；REST API 须 EXA_API_KEY"),
    RecipeChannelDef("tavily", 1, "1. 语义搜索与读页", "MODEL_DRIVEN", "required", env_vars=("TAVILY_API_KEY",), mcp_name="tavily", mutex_group="web_search", signals=("web_search",), fallback="改用 Exa 或宿主 Web 搜索"),
    RecipeChannelDef("brave", 1, "1. 语义搜索与读页", "MODEL_DRIVEN", "required", env_vars=("BRAVE_API_KEY",), mcp_name="brave", mutex_group="web_search", signals=("web_search",), fallback="改用 Exa 或宿主 Web 搜索"),
    RecipeChannelDef("jina-reader", 1, "1. 语义搜索与读页", "MODEL_DRIVEN", "optional", env_vars=("JINA_API_KEY",), mutex_group="page_reader", signals=("page_read",), fallback="改用官网 Markdown 或宿主抓页", note="单页正文可能较大，须先抽取相关章节"),
    RecipeChannelDef("firecrawl", 1, "1. 语义搜索与读页", "MODEL_DRIVEN", "required", env_vars=("FIRECRAWL_API_KEY",), mcp_name="firecrawl", mutex_group="page_reader", signals=("page_read",), fallback="改用 Jina Reader（自托管 Firecrawl 除外）"),
    # Cat 2
    RecipeChannelDef("awesome-meta", 2, "2. GitHub 生态扩展", "HYBRID", "optional", env_vars=("GITHUB_TOKEN", "GH_TOKEN"), signals=("code_lib", "selfhost_app"), note="先定位 sindresorhus/awesome 子目录再传 --awesome-repos", default_borderline=True),
    RecipeChannelDef("gh-code-search", 2, "2. GitHub 生态扩展", "HYBRID", "required", env_vars=("GITHUB_TOKEN", "GH_TOKEN"), signals=("code_search",), fallback="降级 Grep.app MCP"),
    RecipeChannelDef("gh-discussions", 2, "2. GitHub 生态扩展", "HYBRID", "required", env_vars=("GITHUB_TOKEN", "GH_TOKEN"), signals=("code_search",), fallback="降级宿主 site:github.com/.../discussions"),
    # Cat 4 (container & OS package managers kept in recipe layer)
    RecipeChannelDef("docker-hub", 4, "4. 容器与系统包源", "HYBRID", "optional", env_vars=("DOCKER_TOKEN",), signals=("containers",), note="核验 publisher/tag/digest/架构，不拉取镜像"),
    RecipeChannelDef("ghcr", 4, "4. 容器与系统包源", "HYBRID", "optional", env_vars=("GITHUB_TOKEN", "GH_TOKEN"), signals=("containers",), note="公开镜像 401 为匿名 Bearer 挑战；私有镜像须 GITHUB_TOKEN"),
    RecipeChannelDef("homebrew", 4, "4. 容器与系统包源", "HYBRID", "none", signals=("containers",), note="formulae.brew.sh/api/formula/<name>.json"),
    RecipeChannelDef("winget", 4, "4. 容器与系统包源", "HYBRID", "optional", env_vars=("GITHUB_TOKEN", "GH_TOKEN"), signals=("containers",), note="microsoft/winget-pkgs manifest"),
    # Cat 5
    RecipeChannelDef("llms-txt", 5, "5. 实时文档与源码审讯", "MODEL_DRIVEN", "none", signals=("code_lib", "standards"), note="仅读 /llms.txt 导航索引，勿默认拉取 llms-full.txt", default_borderline=True),
    RecipeChannelDef("deepwiki", 5, "5. 实时文档与源码审讯", "MCP", "none", mcp_name="deepwiki", signals=("code_search",), note="单仓单问题；结论仅作 INFERENCE，关键断言须回源码"),
    RecipeChannelDef("grep-app", 5, "5. 实时文档与源码审讯", "MCP", "none", mcp_name="grep-app", signals=("code_search",), note="字面代码定位，零命中时放宽 path"),
    # Cat 6
    RecipeChannelDef("openalternative", 6, "6. 聚合站、平替与雷达", "HYBRID", "none", signals=("selfhost_app",), note="原始 HTML ~1 MB，先提取名称与链接", default_borderline=True),
    RecipeChannelDef("cncf-landscape", 6, "6. 聚合站、平替与雷达", "HYBRID", "none", signals=("containers",), note="官方 YAML ~1.17 MB，仅按类别投影少数字段"),
    RecipeChannelDef("thoughtworks-radar", 6, "6. 聚合站、平替与雷达", "HYBRID", "none", signals=("standards",), note="记录 ring 与 edition 日期"),
    RecipeChannelDef("star-history", 6, "6. 聚合站、平替与雷达", "HYBRID", "none", signals=("selfhost_app",), note="仅用于核查异常刷星或增速拐点", default_borderline=True),
    RecipeChannelDef("product-hunt", 6, "6. 聚合站、平替与雷达", "HYBRID", "required", env_vars=("PRODUCTHUNT_TOKEN",), signals=("selfhost_app",), fallback="放弃或降级 site:producthunt.com（直连网页易 403）"),
    RecipeChannelDef("aitoolnet", 6, "6. 聚合站、平替与雷达", "HYBRID", "none", signals=("agent_skill", "mcp_tool"), fallback="直连网页易 403，降级 site:aitoolnet.com"),
    # Cat 7
    RecipeChannelDef("reddit", 7, "7. 技术论坛与工程博客", "MODEL_DRIVEN", "none", signals=("selfhost_app", "code_lib"), note="走宿主 site:reddit.com（直连 API 须 OAuth）", default_borderline=True),
    RecipeChannelDef("v2ex", 7, "7. 技术论坛与工程博客", "MODEL_DRIVEN", "none", signals=("zh_ecosystem",), note="走宿主 site:v2ex.com（API v2 须 V2EX_TOKEN）"),
    RecipeChannelDef("eng-blogs", 7, "7. 技术论坛与工程博客", "MODEL_DRIVEN", "none", signals=("web_search", "benchmarks"), note="查一手架构复盘与迁移长文"),
    # Cat 8
    RecipeChannelDef("swe-bench", 8, "8. 学术、评测与官方标准", "HYBRID", "none", signals=("benchmarks", "agent_skill"), note="固定分集、日期与预算口径"),
    RecipeChannelDef("lmarena", 8, "8. 学术、评测与官方标准", "HYBRID", "optional", env_vars=("HF_TOKEN",), signals=("benchmarks", "model_weights"), note="优先固定 HF 数据集 snapshot"),
    RecipeChannelDef("artificial-analysis", 8, "8. 学术、评测与官方标准", "HYBRID", "required", env_vars=("ARTIFICIAL_ANALYSIS_API_KEY",), signals=("benchmarks", "model_weights"), fallback="放弃或降级 site:artificialanalysis.ai（网页壳 ~1 MB）"),
    RecipeChannelDef("techempower", 8, "8. 学术、评测与官方标准", "HYBRID", "none", signals=("benchmarks",), note="避开 JS 空壳，读官方仓库结果 JSON"),
    RecipeChannelDef("clickbench", 8, "8. 学术、评测与官方标准", "HYBRID", "none", signals=("benchmarks",), note="读官方仓库结果 JSON 与运行说明"),
    RecipeChannelDef("specs-standards", 8, "8. 学术、评测与官方标准", "HYBRID", "none", signals=("standards", "mcp_tool", "agent_skill"), note="IETF RFC / W3C / TC39 / PEP / Rust RFCs / MCP & agentskills.io Spec"),
)

INTENT_DEFAULT_GROUPS: dict[str, list[str]] = {
    "code_lib": ["G0", "G1", "G4"],
    "ai_agent": ["G0", "G1", "G3", "G4", "G5"],
    "product_alt": ["G0", "G1", "G2", "G4"],
    "infra": ["G0", "G1", "G2", "G4", "G5"],
}

INTENT_DEFAULT_SIGNALS: dict[str, tuple[str, ...]] = {
    "code_lib": ("code_lib",),
    "ai_agent": ("code_lib", "mcp_tool", "agent_skill", "model_weights", "academic_sota"),
    "product_alt": ("code_lib", "selfhost_app"),
    "infra": ("code_lib", "selfhost_app", "containers", "standards"),
}

DEPTH_EXCERPT_LIMITS: dict[str, int] = {
    DepthLevel.D1.value: 600,
    DepthLevel.D2.value: 1200,
    DepthLevel.D3.value: 2000,
}

_SIGNAL_PATTERNS: list[tuple[str, str]] = [
    ("zh_ecosystem", r"[\u4e00-\u9fff]|chinese|china|cn\b|qwen|deepseek|modelscope|v2ex|中文|国内"),
    ("mcp_tool", r"\bmcp\b|model context protocol"),
    ("agent_skill", r"\bskill(?:s)?\b|clawhub|agentskills|agent plugin|claude code"),
    ("model_weights", r"\b(?:llm|vlm|ocr|asr|tts|stt|embedding|rerank(?:er)?|whisper|weights|checkpoint|gguf|diffusion|model)\b|模型|权重|向量模型|语音识别"),
    ("dataset", r"\b(?:dataset|corpus|jsonl|fine-?tun(?:e|ing)|eval set|training data)\b|数据集|语料|训练集|评测集"),
    ("academic_sota", r"\b(?:paper|arxiv|sota|rag|rerank|hybrid search|layout|parser|agentic|compression|pruning|algorithm)\b|论文|前沿|算法"),
    ("selfhost_app", r"\b(?:self-?host(?:ed|ing)?|alternative|saas|dashboard|workbench|ui|gui|app|open-?source clone)\b|自托管|平替|替代|工作台|面板"),
    ("containers", r"\b(?:docker|container|oci|ghcr|helm|k8s|kubernetes|homebrew|brew|winget|cli install)\b|容器|镜像"),
    ("benchmarks", r"\b(?:benchmark|leaderboard|latency|throughput|qps|swe-?bench|lmarena|techempower|clickbench|compare|vs\b)\b|基准|评测|压测|榜单|对比"),
    ("standards", r"\b(?:rfc|w3c|tc39|pep|spec(?:ification)?|protocol|openapi|oauth|oidc|standard|radar)\b|标准|规范|协议"),
    ("private_assets", r"\b(?:obsidian|logseq|notion|confluence|linear|feishu|lark|yuque|readwise|raindrop|roam|craft|intranet|internal|wiki|vault|bookmarks?|second[- ]?brain|reading[- ]?list|knowledge[- ]?base|\.scout)\b|内网|私有|内部仓|知识库|笔记|灵感库?|收藏夹?|书签|备忘|复盘"),
    ("code_search", r"\b(?:source code|implementation|internals|architecture|discussions)\b|源码|实现细节"),
]

_NOTES_MCP_ALIASES: frozenset[str] = frozenset(
    {
        "notes",
        "notes-mcp",
        "obsidian",
        "logseq",
        "notion",
        "confluence",
        "linear",
        "feishu",
        "lark",
        "yuque",
        "wiki",
        "kb",
        "knowledge-base",
        "readwise",
    }
)


def _matched_notes_mcps(mcp_set: set[str]) -> list[str]:
    return sorted(m for m in mcp_set if m in _NOTES_MCP_ALIASES)

_SIGNAL_DESCRIPTIONS: dict[str, str] = {
    "selfhost_app": "self-hosted apps, UI workbenches, or open-source SaaS alternatives",
    "mcp_tool": "Model Context Protocol (MCP) servers or tools",
    "agent_skill": "coding agent skills or plugin packages (e.g., ClawHub/agentskills)",
    "model_weights": "open-weight AI/ML models or checkpoints (LLM, VLM, OCR, ASR, embedding, reranker)",
    "dataset": "training, fine-tuning, or evaluation datasets/corpora",
    "academic_sota": "research papers, arXiv preprints, or frontier algorithms",
    "zh_ecosystem": "Chinese/China-ecosystem registries (ModelScope, V2EX, Chinese models/docs)",
    "code_search": "cross-repo code search, internals, DeepWiki, or GitHub Discussions",
    "private_assets": "user's own private knowledge base or notes of any kind (local docs, vault, bookmarks/ideas collection, team wiki, internal repos, historical .scout/, or connected notes MCP)",
    "containers": "Docker/OCI images, GHCR, Kubernetes/CNCF, Homebrew, or Winget packages",
    "benchmarks": "public benchmarks, leaderboards, or throughput/latency comparisons",
    "standards": "official specs or RFCs (IETF, W3C, TC39, PEP, Rust RFC, OpenAPI, MCP spec)",
}


def get_recipe_section_ranges(recipes_path: Path | None = None) -> dict[str, str]:
    """Return mapping of recipe section heading ('1. ...') to 'start-end' 1-based line ranges."""
    target = recipes_path or (Path(__file__).resolve().parent.parent / "references" / "channel-recipes.md")
    if not target.is_file():
        return {}
    lines = target.read_text(encoding="utf-8").splitlines()
    starts: list[tuple[int, str]] = []
    for idx, line in enumerate(lines, start=1):
        m = re.match(r"^##\s+(\d+\.\s+.+?)\s*$", line)
        if m:
            starts.append((idx, m.group(1)))
    out: dict[str, str] = {}
    for pos, (start_ln, title) in enumerate(starts):
        end_ln = starts[pos + 1][0] - 1 if pos + 1 < len(starts) else len(lines)
        while end_ln > start_ln and not lines[end_ln - 1].strip():
            end_ln -= 1
        out[title] = f"{start_ln}-{end_ln}"
    return out


def infer_signals_with_sidecar(
    intent: str,
    query: str = "",
    goal: str = "",
    explicit_signals: list[str] | None = None,
    client: Any = None,
    core_threshold: float = 0.70,
    weak_threshold: float = 0.40,
) -> tuple[set[str], set[str], str]:
    """Use optional sidecar decision model for calibrated core/weak signal routing with regex fallback."""
    if explicit_signals:
        core, weak = infer_signals(intent, query=query, goal=goal, explicit_signals=explicit_signals)
        return core, weak, "explicit"
    if client is None or not getattr(client, "enabled", False) or not (goal.strip() or query.strip()):
        core, weak = infer_signals(intent, query=query, goal=goal, explicit_signals=None)
        return core, weak, "regex_fallback"

    candidates = list(_SIGNAL_DESCRIPTIONS.keys())
    resp = client.decide(
        "signal_route",
        {
            "intent": intent,
            "goal": goal,
            "query": query,
            "signals": candidates,
            "descriptions": _SIGNAL_DESCRIPTIONS,
        },
    )
    scores = resp.get("scores") if isinstance(resp, dict) else None
    if not isinstance(scores, dict) or not scores:
        core, weak = infer_signals(intent, query=query, goal=goal, explicit_signals=None)
        return core, weak, "regex_fallback"

    core: set[str] = {"code_lib"} if "code_lib" in INTENT_DEFAULT_SIGNALS.get(intent, ("code_lib",)) else set()
    weak: set[str] = set()
    for sig in candidates:
        raw_val = scores.get(sig)
        if not isinstance(raw_val, (int, float)):
            continue
        val = float(raw_val)
        if val >= core_threshold:
            core.add(sig)
        elif val >= weak_threshold:
            weak.add(sig)
    if not core:
        core.add("code_lib")
    weak -= core
    return core, weak, "decision_model"


def _normalize_channel_ids(names: list[str] | None) -> set[str]:
    out: set[str] = set()
    for raw in names or []:
        cleaned = raw.strip().lower()
        if not cleaned:
            continue
        out.add(CHANNEL_ALIASES.get(cleaned, cleaned))
    return out


def infer_signals(intent: str, query: str = "", goal: str = "", explicit_signals: list[str] | None = None) -> tuple[set[str], set[str]]:
    """Return (core_signals, weak_signals) combining intent/explicit signals with query hints."""
    if explicit_signals:
        core = {s.strip().lower() for s in explicit_signals if s.strip().lower() in VALID_SIGNALS}
        return core or set(INTENT_DEFAULT_SIGNALS.get(intent, ("code_lib",))), set()

    blob = f"{goal} {query}".lower()
    detected: set[str] = set()
    for sig, pattern in _SIGNAL_PATTERNS:
        if re.search(pattern, blob, flags=re.IGNORECASE):
            detected.add(sig)

    base = set(INTENT_DEFAULT_SIGNALS.get(intent, ("code_lib",)))
    # Narrow ai_agent so a query specifically about MCP/skills doesn't drag model weights blindly
    if intent == "ai_agent":
        specific_ai = detected & {"mcp_tool", "agent_skill", "model_weights", "dataset", "academic_sota"}
        core = {"code_lib"} | (specific_ai if specific_ai else {"mcp_tool", "model_weights"})
        weak = ({"academic_sota", "dataset", "agent_skill", "mcp_tool", "model_weights"} - core)
    else:
        core = set(base)
        weak = set()

    for sig in ("mcp_tool", "agent_skill", "model_weights", "dataset", "selfhost_app", "containers", "benchmarks", "standards", "private_assets"):
        if sig in detected:
            core.add(sig)
    # Chinese text in goal alone is a weak signal for China-ecosystem registries unless explicitly requested
    if "zh_ecosystem" in detected:
        if re.search(r"modelscope|v2ex|chinese|中文|国内|qwen|deepseek", blob, flags=re.IGNORECASE):
            core.add("zh_ecosystem")
        else:
            weak.add("zh_ecosystem")
    if "academic_sota" in detected:
        if re.search(r"\b(?:paper|arxiv|sota)\b|论文|前沿", blob, flags=re.IGNORECASE):
            core.add("academic_sota")
        else:
            weak.add("academic_sota")
    if "code_search" in detected:
        weak.add("code_search")
    weak -= core
    return core, weak


def _signal_matches_channel(ch: ChannelDef, core_signals: set[str]) -> bool:
    if not ch.signals:
        return True
    # ModelScope channels require BOTH modality signal AND zh_ecosystem
    if ch.id.startswith("modelscope-"):
        modality = set(ch.signals) - {"zh_ecosystem"}
        return "zh_ecosystem" in core_signals and bool(modality & core_signals)
    return bool(set(ch.signals) & core_signals)


def resolve_channels(
    intent: str,
    tech_stack: list[str],
    depth: str = DepthLevel.D2.value,
    include_groups: list[str] | None = None,
    exclude_groups: list[str] | None = None,
    include_channels: list[str] | None = None,
    exclude_channels: list[str] | None = None,
    enable_private: bool = False,
    signals: list[str] | None = None,
    phase: str = "auto",
    permanently_disabled: list[str] | None = None,
    strict_stack: bool = False,
) -> tuple[list[ChannelDef], list[ChannelRunMeta]]:
    """Resolve active CLI channels and record disabled/unauthorized states honestly.

    Precedence:
      exclude_channels > private hard gate > permanently_disabled (unless include_channels)
      > opt_in (unless include_channels) > D1 deep_only skip (unless include_channels)
      > phase filter (discover/verify unless include_channels)
      > include_channels > group / signal selection > stack filter.
    """
    stacks = {s.lower() for s in tech_stack if s.strip()}
    phase_norm = (phase or "auto").strip().lower()
    use_signals = bool(signals)
    sig_set = {s.strip().lower() for s in (signals or []) if s.strip()}
    base_groups = {
        g.upper() for g in (include_groups or INTENT_DEFAULT_GROUPS.get(intent, ["G0", "G1", "G4"]))
    }
    ex_groups = {g.upper() for g in (exclude_groups or [])}
    in_ch = _normalize_channel_ids(include_channels)
    ex_ch = _normalize_channel_ids(exclude_channels)
    perm_dis = _normalize_channel_ids(permanently_disabled)

    active: list[ChannelDef] = []
    skipped_meta: list[ChannelRunMeta] = []

    for ch in CHANNEL_CATALOG:
        # 1. Explicit exclusion always wins
        if ch.id in ex_ch:
            skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="excluded_by_user"))
            continue

        # 2. Private hard gate
        if ch.privacy == "private" and not enable_private:
            requested = ch.id in in_ch or "private_assets" in sig_set or (
                ch.group in base_groups and ch.group not in ex_groups and phase_norm != "verify"
            )
            if requested:
                skipped_meta.append(
                    ChannelRunMeta(ch.id, ch.group, ChannelStatus.UNAUTHORIZED.value, note="requires_explicit_enable_private")
                )
            else:
                skipped_meta.append(
                    ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="private_disabled_by_default")
                )
            continue

        # 3. Permanent user opt-out (can still be force-included explicitly for a single run)
        if ch.id in perm_dis and ch.id not in in_ch:
            skipped_meta.append(
                ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="disabled_in_user_preferences")
            )
            continue

        # 4. Opt-in channels stay disabled unless explicitly included
        if ch.opt_in and ch.id not in in_ch:
            skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="opt_in_channel"))
            continue

        # 5. Depth D1 skips deep_only G4 channels unless explicitly force-included
        if depth == DepthLevel.D1.value and ch.deep_only and ch.id not in in_ch:
            skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="skipped_by_depth_D1"))
            continue

        # 6. Explicit channel inclusion overrides phase/group filters (after safety/depth gates)
        if ch.id in in_ch:
            active.append(ch)
            continue

        # 7. Phase separation (discover vs verify)
        if phase_norm == "discover" and ch.phase != "discover":
            skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="deferred_to_verify_phase"))
            continue
        if phase_norm == "verify" and ch.phase != "verify" and not (include_groups and ch.group in base_groups):
            skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="skipped_in_verify_phase"))
            continue

        # 8. Group or multi-label signal selection
        if ch.group in ex_groups:
            skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="excluded_group_by_user"))
            continue
        if use_signals and include_groups is None:
            if ch.phase == "discover" and ch.privacy != "local" and not _signal_matches_channel(ch, sig_set):
                skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="not_selected_by_signals"))
                continue
        else:
            if ch.group not in base_groups:
                skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="not_selected_by_intent"))
                continue

        # 9. Language stack filter for language-specific registries
        if ch.stacks:
            if stacks and not (set(ch.stacks) & stacks):
                skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="filtered_by_tech_stack"))
                continue
            if strict_stack and not stacks:
                skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="no_matching_tech_stack"))
                continue

        active.append(ch)

    return active, skipped_meta


def _env_present(env_vars: tuple[str, ...]) -> list[str]:
    return [v for v in env_vars if os.environ.get(v, "").strip()]


def build_preflight_report(
    target_cli_channels: list[str],
    target_recipe_channels: list[str],
    depth: str,
    sidecar_status: dict[str, Any],
    prefs: dict[str, Any],
    has_gh_token: bool = False,
    host_has_search: bool = False,
    configured_mcp: list[str] | None = None,
    enable_private: bool = False,
) -> dict[str, Any]:
    """Build a masked preflight checklist for ONLY the planned channels & sidecar."""
    mcp_set = {m.strip().lower() for m in (configured_mcp or []) if m.strip()}
    perm_dis = set(prefs.get("disabled_channels") or [])
    cli_map = {c.id: c for c in CHANNEL_CATALOG}
    rec_map = {r.id: r for r in RECIPE_CHANNELS}

    tier_a_required: list[dict[str, Any]] = []
    tier_b_private: list[dict[str, Any]] = []
    tier_c_optional: list[dict[str, Any]] = []
    ready: list[dict[str, Any]] = []
    satisfied_by_peer: list[dict[str, Any]] = []
    skipped_permanent: list[str] = []

    # Sidecar decision model: prompt user before discovery at all depths unless permanently opted out
    if sidecar_status.get("configured"):
        ready.append({"id": "sidecar", "protocol": sidecar_status.get("protocol"), "model": sidecar_status.get("model")})
    elif not prefs.get("skip_sidecar_prompt"):
        tier_a_required.append(
            {
                "id": "sidecar",
                "kind": "sidecar",
                "env_vars": ["TYPESAFE_API_KEY", "SCOUT_DECISION_API_KEY"],
                "options": [
                    "configure (typesafe Jev 或关闭思考的非推理小模型，勿用长 CoT 推理模型)",
                    "skip_once (--no-sidecar)",
                    "skip_always (channel-prefs --skip-sidecar-prompt)",
                ],
                "note": "默认推荐 TypeSafe AI Jev (https://api.typesafe.ai/v1, jev-latest)；若用 OpenAI/Anthropic 兼容侧车请关闭长思考 CoT 以免超时与隐性 token 膨胀",
            }
        )
    else:
        tier_c_optional.append(
            {
                "id": "sidecar",
                "kind": "sidecar",
                "env_vars": ["TYPESAFE_API_KEY", "SCOUT_DECISION_API_KEY"],
                "note": "已设 skip_sidecar_prompt，默认以 --no-sidecar 继续（不阻塞）",
            }
        )

    # Check whether mutually exclusive recipe slots are already covered
    satisfied_mutex: set[str] = set()
    if host_has_search:
        satisfied_mutex.add("web_search")
    for rid in target_recipe_channels:
        rec = rec_map.get(rid)
        if not rec or not rec.mutex_group or rid in perm_dis:
            continue
        if (rec.mcp_name and rec.mcp_name in mcp_set) or _env_present(rec.env_vars):
            satisfied_mutex.add(rec.mutex_group)

    gh_prompted = False
    for cid in _normalize_channel_ids(target_cli_channels):
        ch = cli_map.get(cid)
        if not ch or ch.auth == "none":
            continue
        if cid in perm_dis:
            skipped_permanent.append(cid)
            continue
        if "GITHUB_TOKEN" in ch.env_vars:
            if gh_prompted:
                continue
            gh_prompted = True
            if has_gh_token or _env_present(ch.env_vars):
                ready.append({"id": "github-rest", "env_vars": _env_present(ch.env_vars) or ["gh_auth"]})
            elif depth in (DepthLevel.D2.value, DepthLevel.D3.value):
                tier_c_optional.append(
                    {
                        "id": "github-rest",
                        "kind": "cli",
                        "env_vars": ["GITHUB_TOKEN", "GH_TOKEN"],
                        "note": "未认证 GitHub REST 配额极低（core 60/h, search 10/min），建议 gh auth login 或设 GITHUB_TOKEN；也可继续匿名尝试",
                    }
                )
            continue
        present = _env_present(ch.env_vars)
        if ch.auth == "private":
            if enable_private and present:
                ready.append({"id": cid, "env_vars": present})
            else:
                note = (
                    "已检测到本地私有知识库目录变量，默认关闭，须本轮明确授权并传 --enable-private"
                    if present
                    else "上下文/需求涉及私有知识库，默认关闭，须确认目录（SCOUT_PRIVATE_KB_DIRS）并明确授权 --enable-private"
                )
                tier_b_private.append(
                    {
                        "id": cid,
                        "kind": "cli",
                        "configured_env": present,
                        "env_vars": list(ch.env_vars),
                        "options": ["authorize_once (--enable-private)", "skip_once", f"disable_permanently (channel-prefs --disable {cid})"],
                        "note": note,
                    }
                )
        elif present:
            ready.append({"id": cid, "env_vars": present})
        elif ch.auth == "optional":
            tier_c_optional.append({"id": cid, "kind": "cli", "env_vars": list(ch.env_vars), "note": "匿名可用，配 Key 可提额/访问门控资源"})

    for rid in sorted(set(target_recipe_channels)):
        rec = rec_map.get(rid)
        if not rec or rec.auth == "none":
            continue
        if rid in perm_dis:
            skipped_permanent.append(rid)
            continue
        present = _env_present(rec.env_vars)
        if "GITHUB_TOKEN" in rec.env_vars and has_gh_token and "gh_auth" not in present:
            present.append("gh_auth")
        matched_notes = _matched_notes_mcps(mcp_set) if rec.id == "notes-mcp" else []
        mcp_ready = bool((rec.mcp_name and rec.mcp_name in mcp_set) or matched_notes)
        if rec.auth == "private":
            if enable_private and (present or mcp_ready):
                ready.append({"id": rid, "env_vars": present, "mcp": ",".join(matched_notes) if matched_notes else rec.mcp_name})
                continue
            entry_priv: dict[str, Any] = {
                "id": rid,
                "kind": "recipe",
                "category": rec.category,
                "mode": rec.mode,
                "env_vars": list(rec.env_vars),
                "fallback": rec.fallback,
                "options": ["authorize_once", "skip_once", f"disable_permanently (channel-prefs --disable {rid})"],
                "note": (
                    f"已检测到知识库/笔记 MCP（{', '.join(matched_notes)}），默认关闭，须本轮明确授权后再优先检索"
                    if matched_notes
                    else rec.note
                ),
            }
            if matched_notes:
                entry_priv["detected_mcp"] = matched_notes
            tier_b_private.append(entry_priv)
            continue
        if present or mcp_ready:
            ready.append({"id": rid, "env_vars": present, "mcp": rec.mcp_name if mcp_ready else ""})
            continue
        if rec.mutex_group and rec.mutex_group in satisfied_mutex:
            satisfied_by_peer.append({"id": rid, "mutex_group": rec.mutex_group, "note": "同槽位已有可用来源，跳过重复询问"})
            continue
        entry = {
            "id": rid,
            "kind": "recipe",
            "category": rec.category,
            "mode": rec.mode,
            "env_vars": list(rec.env_vars),
            "fallback": rec.fallback,
            "note": rec.note,
        }
        if rec.auth == "required":
            entry["options"] = ["configure_key", "skip_once", f"disable_permanently (channel-prefs --disable {rid})"]
            tier_a_required.append(entry)
        elif rec.auth == "private":
            entry["options"] = ["authorize_once", "skip_once"]
            tier_b_private.append(entry)
        else:
            tier_c_optional.append(entry)

    return {
        "depth": depth,
        "needs_user_prompt": bool(tier_a_required or tier_b_private),
        "tier_a_required": tier_a_required,
        "tier_b_private_consent": tier_b_private,
        "tier_c_optional_quota": tier_c_optional,
        "ready": ready,
        "satisfied_by_peer": satisfied_by_peer,
        "permanently_disabled": sorted(set(skipped_permanent)),
        "preferences_path": prefs.get("config_path", ""),
    }


def plan_channels(
    intent: str,
    tech_stack: list[str],
    depth: str = DepthLevel.D2.value,
    query: str = "",
    goal: str = "",
    signals: list[str] | None = None,
    enable_private: bool = False,
    prefs: dict[str, Any] | None = None,
    sidecar_status: dict[str, Any] | None = None,
    has_gh_token: bool = False,
    host_has_search: bool = False,
    configured_mcp: list[str] | None = None,
    extra_recipe_channels: list[str] | None = None,
    client: Any = None,
    has_local_scout_history: bool = False,
) -> dict[str, Any]:
    """Produce a dry-run discover routing plan with Core / Borderline (hesitation zone) / Skip."""
    active_prefs = prefs or {"disabled_channels": [], "skip_sidecar_prompt": False, "config_path": ""}
    perm_dis = set(active_prefs.get("disabled_channels") or [])
    core_sigs, weak_sigs, signal_mode = infer_signals_with_sidecar(
        intent, query=query, goal=goal, explicit_signals=signals, client=client
    )

    core_defs, skipped_metas = resolve_channels(
        intent=intent,
        tech_stack=tech_stack,
        depth=depth,
        enable_private=enable_private,
        signals=sorted(core_sigs),
        phase="discover",
        permanently_disabled=sorted(perm_dis),
        strict_stack=True,
    )
    core_ids = [c.id for c in core_defs]

    borderline_reasons = {
        "hf-papers": "前沿 AI 精选论文（附 GitHub 代码仓）",
        "arxiv": "全学科预印本检索，适合算法/架构对比",
        "hf-datasets": "公开 AI 数据集检索",
        "modelscope-models": "中文/国内镜像模型生态",
        "modelscope-datasets": "中文/国内镜像数据集生态",
        "modelscope-mcp": "中文 MCP Server 目录",
        "clawhub": "Agent Skill 目录",
        "mcp-registry": "官方 MCP Server 注册表",
        "hf-models": "Hugging Face 开源模型权重",
        "selfhst": "自托管平替目录",
        "awesome-list": "若已有垂直 awesome 仓，可传 --awesome-repos 扩召回",
        "awesome-diff": "追踪 awesome 仓近期新增条目提交",
    }
    borderline: list[dict[str, str]] = []
    combined_sigs = core_sigs | weak_sigs
    for ch in CHANNEL_CATALOG:
        if ch.phase != "discover" or ch.id in core_ids or ch.id in perm_dis or ch.privacy != "public":
            continue
        if ch.opt_in:
            continue
        if ch.stacks:
            continue
        if _signal_matches_channel(ch, combined_sigs):
            borderline.append({"id": ch.id, "group": ch.group, "reason": borderline_reasons.get(ch.id, "弱信号相关，按需勾选")})
    borderline = borderline[:4]

    recipe_core: list[dict[str, Any]] = []
    recipe_borderline: list[dict[str, Any]] = []
    extra_rec = {r.strip().lower() for r in (extra_recipe_channels or []) if r.strip()}
    for rec in RECIPE_CHANNELS:
        if rec.id in perm_dis:
            continue
        r_sigs = set(rec.signals)
        item_dict = {
            "id": rec.id,
            "category": rec.category,
            "section": rec.recipe_section,
            "mode": rec.mode,
            "auth": rec.auth,
            "env_vars": list(rec.env_vars),
            "fallback": rec.fallback,
            "note": rec.note,
        }
        if rec.id in extra_rec or (r_sigs & core_sigs and rec.auth != "required" and not rec.default_borderline):
            recipe_core.append(item_dict)
        elif r_sigs & (core_sigs | weak_sigs):
            recipe_borderline.append(item_dict)
    recipe_borderline = recipe_borderline[:4]

    section_ranges = get_recipe_section_ranges()
    recipe_sections = sorted({r["section"] for r in recipe_core})
    recipe_section_lines = {
        sec: section_ranges[sec]
        for sec in sorted({r["section"] for r in (recipe_core + recipe_borderline)})
        if sec in section_ranges
    }
    gh_discover_cost = sum(1 for cid in core_ids if cid in ("gh-evergreen", "gh-nextgen", "gh-topics"))
    est_verify_cost = 0 if depth == DepthLevel.D1.value else 24  # ~3 candidates * (gh-inspect 6-7 + gh-pitfalls 1)

    # Surface private sources in preflight ONLY when concrete context/env/MCP/repo signals exist (zero assumption for general users)
    mcp_norm = {m.strip().lower() for m in (configured_mcp or []) if m.strip()}
    private_cli_targets: list[str] = []
    if (
        (_env_present(("SCOUT_PRIVATE_KB_DIRS", "SCOUT_PRIVATE_KB_DIR")) or "private_assets" in core_sigs)
        and "private_kb" not in perm_dis
    ):
        private_cli_targets.append("private_kb")

    private_recipe_targets: list[str] = []
    if has_local_scout_history and "history-scout" not in perm_dis:
        private_recipe_targets.append("history-scout")
    if _matched_notes_mcps(mcp_norm) and "notes-mcp" not in perm_dis:
        private_recipe_targets.append("notes-mcp")

    preflight = build_preflight_report(
        target_cli_channels=core_ids + private_cli_targets + (["gh-inspect", "gh-pitfalls", "context7"] if depth != DepthLevel.D1.value else []),
        target_recipe_channels=[r["id"] for r in recipe_core] + sorted(extra_rec) + private_recipe_targets,
        depth=depth,
        sidecar_status=sidecar_status or {"configured": False},
        prefs=active_prefs,
        has_gh_token=has_gh_token,
        host_has_search=host_has_search,
        configured_mcp=configured_mcp,
        enable_private=enable_private,
    )

    return {
        "intent": intent,
        "depth": depth,
        "tech_stack": [s.lower() for s in tech_stack if s.strip()],
        "core_signals": sorted(core_sigs),
        "weak_signals": sorted(weak_sigs),
        "signal_routing_mode": signal_mode,
        "core_channels": core_ids,
        "borderline_channels": borderline,
        "verify_phase_channels": [c.id for c in CHANNEL_CATALOG if c.phase == "verify" and c.id not in perm_dis]
        if depth != DepthLevel.D1.value
        else [],
        "skipped_count": len(skipped_metas),
        "recipe_core": recipe_core,
        "recipe_borderline": recipe_borderline,
        "recipe_sections_to_load": recipe_sections,
        "recipe_section_lines": recipe_section_lines,
        "estimated_github_requests": {
            "discover_pass": gh_discover_cost,
            "verify_pass_3_repos": est_verify_cost,
        },
        "needs_confirmation": bool(preflight["needs_user_prompt"] or borderline or any(r["auth"] in ("required", "private") for r in recipe_borderline)),
        "preflight": preflight,
    }


def list_catalog_summary() -> list[dict[str, Any]]:
    return [
        {
            "id": c.id,
            "group": c.group,
            "privacy": c.privacy,
            "phase": c.phase,
            "deep_only": c.deep_only,
            "opt_in": c.opt_in,
            "stacks": list(c.stacks),
            "signals": list(c.signals),
            "auth": c.auth,
            "env_vars": list(c.env_vars),
        }
        for c in CHANNEL_CATALOG
    ]


def list_recipe_catalog_summary() -> list[dict[str, Any]]:
    return [
        {
            "id": r.id,
            "category": r.category,
            "recipe_section": r.recipe_section,
            "mode": r.mode,
            "auth": r.auth,
            "env_vars": list(r.env_vars),
            "mutex_group": r.mutex_group,
            "fallback": r.fallback,
        }
        for r in RECIPE_CHANNELS
    ]
