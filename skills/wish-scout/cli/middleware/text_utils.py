"""Shared CJK-aware tokenization, canonical entity keys, and L0 deterministic denoising."""
from __future__ import annotations

import re
from typing import Any

from cli.schemas import EvidenceItem

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "cannot",
    "did", "do", "does", "for", "from", "has", "have", "in", "into", "is",
    "it", "its", "no", "not", "of", "on", "or", "that", "the", "this", "to",
    "was", "were", "will", "with", "without", "using", "used", "use", "tool",
    "tools", "system", "project", "based", "support", "supported", "supports",
    "一个", "一种", "用于", "支持", "实现", "可以", "需要", "使用", "基于", "进行",
    "以及", "或者", "如果", "相关", "通过", "提供", "目前", "方案", "工具", "系统",
}

PITFALL_CUES = (
    "root cause", "workaround", "wontfix", "not planned", "breaking",
    "memory leak", "oom", "deadlock", "race condition", "regression",
    "deprecated", "abandoned", "unmaintained", "limitation", "bottleneck",
    "migrated to", "switched to", "replaced by", "stopped using", "regret",
    "caveat", "drawback", "slow", "corrupt", "crash", "incompatible",
    "内存泄漏", "废弃", "停更", "缺陷", "限制", "瓶颈", "迁移", "坑",
)

PAPER_CUES = (
    "we propose", "we introduce", "we present", "outperform", "state-of-the-art",
    "sota", "benchmark", "limitation", "drawback", "latency", "throughput",
    "open-source", "open source", "github.com", "code is available", "weights",
    "ablation", "achieve", "reduces", "faster than",
)

LOW_SIGNAL_REPO_TAGS = {
    "awesome", "awesome-list", "curated-list", "tutorial", "tutorials",
    "roadmap", "interview", "interview-questions", "cheatsheet", "cheat-sheet",
    "course", "courses", "learning", "resources", "study-notes", "books",
}

HF_NOISE_TAG_EXACT = {
    "pytorch", "tf", "jax", "safetensors", "transformers", "endpoints_compatible",
    "autotrain_compatible", "text-generation-inference", "custom_code",
    "eval-results", "has_space", "conversational", "en",
}

HF_NOISE_TAG_PREFIXES = ("region:", "doi:", "arxiv:", "dataset:", "license:")

_GH_URL_RE = re.compile(r"https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:[/?#]|$)", re.IGNORECASE)
_ARXIV_ID_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf)/|huggingface\.co/papers/)(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)
_HF_QUANT_SUFFIX_RE = re.compile(r"[-_](?:gguf|ggml|awq|gptq|exl2|fp8|fp16|bf16|int4|int8|mlx(?:[-_]\w+)?)$", re.IGNORECASE)
_ENV_SECTION_RE = re.compile(
    r"(?im)^#{1,6}\s*(?:environment|system\s+info(?:rmation)?|version(?:s|\s+info)?|desktop|os|additional\s+context|checklist|screenshots?)\s*\n(?:(?!#{1,6}\s|[ \t]*\n).*\n?)*"
)
_FENCED_BLOCK_RE = re.compile(r"```[^\n]*\n([\s\S]*?)```")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？])\s+|\n+")


def tokenize(text: str) -> list[str]:
    """Return lowercase ASCII/identifier tokens and overlapping CJK bigrams."""
    if not text:
        return []
    tokens: list[str] = []
    for chunk in re.findall(r"[A-Za-z0-9_+-]{2,}|[\u4e00-\u9fff]+", text):
        if "\u4e00" <= chunk[0] <= "\u9fff":
            if len(chunk) == 1:
                continue
            for idx in range(len(chunk) - 1):
                tokens.append(chunk[idx : idx + 2])
        else:
            tokens.append(chunk.lower())
    return tokens


def tokenize_set(text: str, drop_stopwords: bool = False) -> set[str]:
    toks = set(tokenize(text))
    return toks - STOPWORDS if drop_stopwords else toks


def _collapse_long_fences(text: str, max_lines: int = 5) -> str:
    def _repl(match: re.Match[str]) -> str:
        body_lines = match.group(1).splitlines()
        if len(body_lines) <= max_lines:
            return match.group(0)
        head = "\n".join(body_lines[:3])
        return f"```\n{head}\n... [{len(body_lines) - 3} lines omitted]\n```"

    return _FENCED_BLOCK_RE.sub(_repl, text)


def _collapse_tracebacks(text: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    skipped = 0
    for ln in lines:
        stripped = ln.strip()
        is_frame = bool(
            re.match(r"^(?:at\s+\S+\s*\(|File\s+\".*\",\s+line\s+\d+|#\d+\s+0x[0-9a-f]+|\s*\^+\s*$)", stripped)
        )
        if is_frame:
            skipped += 1
            continue
        if skipped:
            out.append(f"[{skipped} stack frames omitted]")
            skipped = 0
        out.append(ln)
    if skipped:
        out.append(f"[{skipped} stack frames omitted]")
    return "\n".join(out)


def _extractive_select(
    text: str,
    query: str,
    cues: tuple[str, ...],
    max_chars: int,
    keep_first: bool = True,
    keep_last: int = 0,
) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]
    sentences = [re.sub(r"\s+", " ", s) for s in sentences]
    if len(sentences) <= 2:
        return cleaned[: max(0, max_chars - 1)].rstrip() + "…"

    q_tokens = tokenize_set(query, drop_stopwords=True)
    n = len(sentences)
    selected: list[int] = []
    if keep_first:
        selected.append(0)
    scored: list[tuple[float, int]] = []
    tail_start = max(1, n - keep_last) if keep_last > 0 else n
    for idx, sent in enumerate(sentences):
        if idx in selected:
            continue
        low = sent.lower()
        s_toks = tokenize_set(sent, drop_stopwords=True)
        q_hit = len(q_tokens & s_toks) / max(len(q_tokens), 1) if q_tokens else 0.0
        cue_hit = sum(1 for c in cues if c in low)
        pos_bonus = 0.6 if idx >= tail_start else 0.0
        score = q_hit * 2.0 + min(cue_hit, 3) * 1.1 + pos_bonus
        if score > 0:
            scored.append((score, idx))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))

    budget = sum(len(sentences[i]) for i in selected)
    for _score, idx in scored:
        add_len = len(sentences[idx]) + 3
        if budget + add_len <= max_chars:
            selected.append(idx)
            budget += add_len
        elif len(selected) == (1 if keep_first else 0):
            selected.append(idx)
            break

    selected.sort()
    joined = " … ".join(sentences[i] for i in selected)
    if len(joined) > max_chars:
        return joined[: max(0, max_chars - 1)].rstrip() + "…"
    return joined


def strip_markdown_badges(text: str) -> str:
    cleaned = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", "", text)
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def clean_hf_tags(tags: list[Any], limit: int = 8) -> list[str]:
    out: list[str] = []
    for raw in tags:
        tag = str(raw or "").strip()
        low = tag.lower()
        if not tag or low in HF_NOISE_TAG_EXACT or low.startswith(HF_NOISE_TAG_PREFIXES):
            continue
        if low.startswith("base_model:"):
            tag = "base:" + tag.split(":", 1)[1].split(":")[-1]
        if tag not in out:
            out.append(tag)
        if len(out) >= limit:
            break
    return out


def clean_excerpt(channel: str, text: str, query: str = "", max_chars: int = 1200) -> str:
    """Apply channel-aware L0 deterministic denoising while retaining verbatim spans."""
    raw = (text or "").strip()
    if not raw:
        return ""

    if channel == "gh-pitfalls":
        s = re.sub(r"<!--[\s\S]*?-->", " ", raw)
        s = _ENV_SECTION_RE.sub(" ", s)
        s = strip_markdown_badges(s) if "```" not in s else re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
        s = _collapse_long_fences(s, max_lines=5)
        s = _collapse_tracebacks(s)
        s = re.sub(r"(?m)^\s*-\s*\[[ xX]\]\s+.*$", "", s)
        s = re.sub(r"\n{3,}", "\n\n", s).strip() or raw
        return _extractive_select(s, query, PITFALL_CUES, max_chars=max_chars, keep_first=True, keep_last=1)

    if channel == "hn-pitfalls":
        s = re.sub(r"\[quote\][\s\S]*?\[/quote\]", " ", raw, flags=re.IGNORECASE)
        s = re.sub(r"\s+", " ", s).strip() or raw
        return _extractive_select(s, query, PITFALL_CUES, max_chars=max_chars, keep_first=True, keep_last=0)

    if channel in ("arxiv", "hf-papers", "hf") and len(raw) > 260 and not raw.startswith("tags:"):
        return _extractive_select(raw, query, PAPER_CUES, max_chars=max_chars, keep_first=True, keep_last=2)

    if channel in ("awesome-list", "awesome-diff"):
        return strip_markdown_badges(raw)[:max_chars]

    if channel == "context7":
        clipped = raw[:max_chars]
        if clipped.count("```") % 2 == 1:
            clipped = clipped.rstrip() + "\n```"
        return clipped

    if channel in ("hf-models", "hf-datasets", "hf-spaces", "hf") and raw.startswith("tags:"):
        tags_part = raw[len("tags:") :].strip()
        kept = clean_hf_tags([t.strip() for t in tags_part.split(",") if t.strip()])
        return (f"tags: {', '.join(kept)}" if kept else raw)[:max_chars]

    return raw[:max_chars]


def canonical_entity_key(item: EvidenceItem) -> str:
    """Derive a cross-channel canonical key for discovery-phase deduplication."""
    if item.bucket in ("health", "pitfalls", "local", "docs"):
        return f"id:{item.evidence_id}"
    url = (item.source_url or "").strip()
    m_gh = _GH_URL_RE.match(url)
    if m_gh:
        owner = m_gh.group(1).lower()
        repo = re.sub(r"\.git$", "", m_gh.group(2).lower())
        if owner not in ("topics", "search", "orgs", "marketplace"):
            return f"gh:{owner}/{repo}"
    m_ax = _ARXIV_ID_RE.search(url)
    if m_ax:
        return f"arxiv:{m_ax.group(1)}"
    if item.channel in ("hf-models", "hf") and "/" in item.title and (item.metrics.get("kind") in (None, "models")):
        name_part = item.title.split("/", 1)[1].lower()
        base = _HF_QUANT_SUFFIX_RE.sub("", name_part)
        if base and base != name_part:
            return f"hf_family:{base}"
    if url:
        return f"url:{url.rstrip('/').lower()}"
    return f"title:{item.channel}:{item.title.strip().lower()}"


def is_list_or_tutorial_repo(item: EvidenceItem) -> bool:
    if item.channel not in ("gh-evergreen", "gh-nextgen", "gh-topics"):
        return False
    title_low = (item.title or "").lower()
    repo_name = title_low.split("/")[-1]
    if repo_name.startswith("awesome-") or repo_name == "awesome":
        return True
    topics = {str(t).lower() for t in (item.metrics.get("topics") or item.metrics.get("matched_topics") or [])}
    if topics & LOW_SIGNAL_REPO_TAGS:
        return True
    excerpt_head = (item.content_excerpt or "")[:120].lower()
    return any(
        phrase in excerpt_head
        for phrase in ("curated list of", "collection of awesome", "interview questions", "cheat sheet")
    )
