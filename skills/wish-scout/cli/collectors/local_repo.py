"""G0 Collector: Local repository (safe rg / git grep) and opt-in private knowledge base."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from cli.schemas import ChannelRunMeta, ChannelStatus, EvidenceItem

DOC_EXTENSIONS = {".md", ".mdx", ".rst", ".txt", ".adoc"}


def _extract_safe_tokens(query: str) -> list[str]:
    raw_tokens = [t.strip() for t in query.split() if t.strip()]
    long_tokens = [t for t in raw_tokens if len(t) >= 3][:4]
    if long_tokens:
        return long_tokens
    return [t for t in raw_tokens if len(t) >= 2][:4]


def _search_tree(
    root: Path,
    channel: str,
    id_prefix: str,
    query: str,
    max_hits: int,
    excerpt_limit: int,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    if not root.exists():
        return ChannelRunMeta(channel, "G0", ChannelStatus.UNAVAILABLE.value, note=f"path not found: {root}"), []

    tokens = _extract_safe_tokens(query)
    if not tokens:
        return ChannelRunMeta(channel, "G0", ChannelStatus.CONFIRMED_ZERO.value, note="no searchable tokens"), []

    escaped_pattern = "|".join(re.escape(t) for t in tokens)

    if shutil.which("rg"):
        cmd = [
            "rg",
            "-n",
            "-i",
            "--max-count",
            "2",
            "--glob",
            "!.git/**",
            "--glob",
            "!.scout/**",
            "--glob",
            "!*.lock",
            "--glob",
            "!package-lock.json",
            "--glob",
            "!*.min.*",
            "--glob",
            "!node_modules/**",
            "--glob",
            "!dist/**",
            "--glob",
            "!build/**",
            "--",
            escaped_pattern,
            str(root),
        ]
        tool_name = "rg"
    elif shutil.which("git") and (root / ".git").exists():
        cmd = ["git", "-C", str(root), "grep", "-n", "-i", "-E", "--", escaped_pattern]
        tool_name = "git-grep"
    else:
        return ChannelRunMeta(channel, "G0", ChannelStatus.UNAVAILABLE.value, note="rg not installed and not a git repo"), []

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
    except Exception as exc:
        return ChannelRunMeta(channel, "G0", ChannelStatus.UNAVAILABLE.value, note=f"{tool_name} error: {exc}"), []

    if proc.returncode == 1:
        return ChannelRunMeta(channel, "G0", ChannelStatus.CONFIRMED_ZERO.value), []
    if proc.returncode not in (0, 1):
        err = (proc.stderr or f"exit code {proc.returncode}").strip()[:200]
        return ChannelRunMeta(channel, "G0", ChannelStatus.UNAVAILABLE.value, note=f"{tool_name} failed: {err}"), []

    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    lower_tokens = [t.lower() for t in tokens]
    candidates: list[tuple[int, int, Path, str, str, str]] = []
    for line in lines[:500]:
        parts = line.split(":", 2)
        raw_loc = parts[0] if parts else str(root)
        loc_path = Path(raw_loc)
        if not loc_path.is_absolute():
            loc_path = root / loc_path
        line_no = parts[1] if len(parts) >= 2 else ""
        snippet = parts[2].strip() if len(parts) == 3 else line
        is_doc = loc_path.suffix.lower() in DOC_EXTENSIONS
        hay = f"{loc_path.name} {snippet}".lower()
        distinct_hits = sum(1 for tok in lower_tokens if tok in hay)
        candidates.append((0 if is_doc else 1, distinct_hits, loc_path, line_no, snippet, "official_doc" if is_doc else "source_code"))

    candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
    items: list[EvidenceItem] = []
    for idx, (_is_code, distinct_hits, loc_path, line_no, snippet, tier) in enumerate(candidates[:max_hits], start=1):
        items.append(
            EvidenceItem(
                evidence_id=f"{id_prefix}_{idx}",
                bucket="local",
                channel=channel,
                title=f"{loc_path.name}:{line_no}" if line_no else loc_path.name,
                source_url=f"file://{loc_path}",
                evidence_tier=tier,
                metrics={"line": line_no, "tool": tool_name, "matched_tokens": distinct_hits},
                content_excerpt=snippet[:excerpt_limit],
            )
        )
    status = ChannelStatus.FOUND.value if items else ChannelStatus.CONFIRMED_ZERO.value
    return ChannelRunMeta(channel, "G0", status, total_fetched=len(lines), returned_count=len(items)), items


def collect_local_repo(
    query: str,
    repo_path: str = ".",
    max_hits: int = 8,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    root = Path(repo_path).resolve()
    return _search_tree(root, "local_repo", "ev_local", query, max_hits=max_hits, excerpt_limit=excerpt_limit)


def collect_private_kb(
    query: str,
    private_dir: str | None = None,
    max_hits: int = 6,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    """Opt-in G0 private KB search via SCOUT_PRIVATE_KB_DIR."""
    raw_dir = (private_dir if private_dir is not None else os.environ.get("SCOUT_PRIVATE_KB_DIR", "")).strip()
    if not raw_dir:
        return ChannelRunMeta("private_kb", "G0", ChannelStatus.UNAVAILABLE.value, note="SCOUT_PRIVATE_KB_DIR not configured"), []
    kb_path = Path(raw_dir).expanduser().resolve()
    return _search_tree(kb_path, "private_kb", "ev_private", query, max_hits=max_hits, excerpt_limit=excerpt_limit)
