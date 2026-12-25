"""G1/G4 Collector: GitHub evergreen, nextgen, topics, pitfalls, 4D inspect, awesome-list, rate-limit."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import os
import re
import shutil
import subprocess
import threading
import urllib.parse
from typing import Any

from cli.collectors.base import http_get_json, scoped_headers
from cli.middleware.text_utils import strip_markdown_badges, tokenize_set
from cli.schemas import ChannelRunMeta, ChannelStatus, DepthLevel, EvidenceItem
from cli.storage.cache import load_cached_json, save_cached_json
from cli.storage.raw_archive import archive_json

GENERIC_TOPICS = {
    "awesome",
    "list",
    "resources",
    "tool",
    "tools",
    "app",
    "cli",
    "git",
    "python",
    "javascript",
    "typescript",
    "rust",
    "go",
    "golang",
    "ai",
    "llm",
    "opensource",
    "open-source",
    "framework",
    "library",
}

_TOKEN_LOCK = threading.Lock()
_GH_TOKEN_CACHE: str | None = None
_GH_TOKEN_RESOLVED = False


def _reset_gh_token_cache() -> None:
    global _GH_TOKEN_CACHE, _GH_TOKEN_RESOLVED
    with _TOKEN_LOCK:
        _GH_TOKEN_CACHE = None
        _GH_TOKEN_RESOLVED = False


def _resolve_github_token() -> str | None:
    global _GH_TOKEN_CACHE, _GH_TOKEN_RESOLVED
    env_tok = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    with _TOKEN_LOCK:
        if _GH_TOKEN_RESOLVED:
            return _GH_TOKEN_CACHE
        token: str | None = None
        if shutil.which("gh"):
            try:
                proc = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=3)
                if proc.returncode == 0 and proc.stdout.strip():
                    token = proc.stdout.strip()
            except Exception:
                token = None
        _GH_TOKEN_CACHE = token
        _GH_TOKEN_RESOLVED = True
        return token


def has_github_token() -> bool:
    return bool(_resolve_github_token())


def _gh_headers(url: str) -> dict[str, str]:
    return scoped_headers(
        url,
        extra_headers={"Accept": "application/vnd.github+json"},
        github_token=_resolve_github_token(),
    )


_GH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def validate_github_repo(repo: str) -> str | None:
    """Validate strictly 'owner/repo' without path traversal, query params, or extra segments."""
    cleaned = (repo or "").strip()
    parts = cleaned.split("/")
    if len(parts) != 2:
        return None
    owner, name = parts
    if not owner or not name or owner in (".", "..") or name in (".", ".."):
        return None
    if not (_GH_SEGMENT_RE.match(owner) and _GH_SEGMENT_RE.match(name)):
        return None
    return f"{owner}/{name}"


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("_")


def check_rate_limit() -> dict[str, Any]:
    url = "https://api.github.com/rate_limit"
    data, status, http_code, note = http_get_json(url, headers=_gh_headers(url))
    if status != ChannelStatus.FOUND or not isinstance(data, dict):
        return {"status": status.value, "http_status": http_code, "note": note}
    resources = data.get("resources")
    if not isinstance(resources, dict):
        return {"status": ChannelStatus.UNAVAILABLE.value, "note": "missing resources object"}
    core = resources.get("core")
    search = resources.get("search")
    if not isinstance(core, dict) or not isinstance(search, dict):
        return {"status": ChannelStatus.UNAVAILABLE.value, "note": "missing core/search resources"}
    code_search = resources.get("code_search") or {}

    warnings: list[str] = []
    core_rem = core.get("remaining")
    search_rem = search.get("remaining")
    if isinstance(core_rem, int) and core_rem < 20:
        warnings.append(f"Core remaining quota low ({core_rem}); configure GITHUB_TOKEN or limit gh-inspect targets.")
    if isinstance(search_rem, int) and search_rem < 5:
        warnings.append(f"Search remaining quota low ({search_rem}); wait for reset before broad GitHub searches.")

    return {
        "status": "ok",
        "authenticated": bool(_resolve_github_token()),
        "core": {"remaining": core_rem, "limit": core.get("limit"), "reset": core.get("reset")},
        "search": {"remaining": search_rem, "limit": search.get("limit"), "reset": search.get("reset")},
        "code_search": {"remaining": code_search.get("remaining"), "limit": code_search.get("limit")},
        "warnings": warnings,
    }


def collect_github_repos(
    run_id: str,
    query: str,
    mode: str = "evergreen",
    per_page: int = 10,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    today = dt.date.today()
    if mode == "evergreen":
        pushed_since = (today - dt.timedelta(days=180)).isoformat()
        full_q = f"{query} stars:>=300 pushed:>={pushed_since} archived:false"
        channel, bucket = "gh-evergreen", "evergreen"
    else:
        created_since = (today - dt.timedelta(days=540)).isoformat()
        pushed_since = (today - dt.timedelta(days=120)).isoformat()
        full_q = f"{query} created:>={created_since} pushed:>={pushed_since} stars:>=30 archived:false"
        channel, bucket = "gh-nextgen", "nextgen"

    url = f"https://api.github.com/search/repositories?q={urllib.parse.quote(full_q)}&sort=stars&order=desc&per_page={per_page}"
    data, status, _, note = http_get_json(url, headers=_gh_headers(url))
    if status != ChannelStatus.FOUND or not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return ChannelRunMeta(channel, "G1", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "missing items array"), []

    raw_path, sha = archive_json(run_id, channel, data)
    raw_items = data.get("items", [])
    total = int(data.get("total_count") or len(raw_items))
    incomplete = bool(data.get("incomplete_results"))

    if not raw_items:
        if incomplete:
            return ChannelRunMeta(channel, "G1", ChannelStatus.UNAVAILABLE.value, raw_archive_path=raw_path, raw_sha256=sha, note="incomplete_results=true with 0 items"), []
        if total > 0:
            return ChannelRunMeta(channel, "G1", ChannelStatus.NONE_FOUND.value, total_fetched=total, raw_archive_path=raw_path, raw_sha256=sha, note="empty page with positive total_count"), []
        return ChannelRunMeta(channel, "G1", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    items = [
        EvidenceItem(
            evidence_id=f"ev_{channel.replace('-', '_')}_{idx}",
            bucket=bucket,
            channel=channel,
            title=r.get("full_name", "unknown"),
            source_url=r.get("html_url", ""),
            version_or_commit=r.get("default_branch", "main"),
            evidence_tier="source_metadata",
            metrics={
                "stars": r.get("stargazers_count", 0),
                "pushed_at": r.get("pushed_at", ""),
                "created_at": r.get("created_at", ""),
                "open_issues": r.get("open_issues_count", 0),
                "language": r.get("language") or "UNKNOWN",
                "license": (r.get("license") or {}).get("spdx_id") or "UNKNOWN",
                "topics": (r.get("topics") or [])[:6],
            },
            content_excerpt=f"{r.get('description') or ''} | topics: {', '.join(r.get('topics') or [])}"[:excerpt_limit],
        )
        for idx, r in enumerate(raw_items, start=1)
    ]
    run_note = "incomplete_results=true (partial hits)" if incomplete else ""
    return (
        ChannelRunMeta(
            channel,
            "G1",
            ChannelStatus.FOUND.value,
            total_fetched=total,
            returned_count=len(items),
            raw_archive_path=raw_path,
            raw_sha256=sha,
            note=run_note,
        ),
        items,
    )


def _derive_topic_slugs(query: str) -> list[str]:
    clean = [re.sub(r"[^a-z0-9-]+", "", tok.lower()).strip("-") for tok in query.split()]
    clean = [t for t in clean if t]
    if not clean:
        return []
    hyphenated = [t for t in clean if "-" in t and t not in GENERIC_TOPICS]
    if hyphenated:
        return hyphenated[:1]
    specific = [t for t in clean if t not in GENERIC_TOPICS]
    if 1 <= len(specific) <= 2:
        return ["-".join(specific)]
    return []


def collect_github_topics(
    run_id: str,
    query: str,
    seed_repos: list[str] | None = None,
    topics: list[str] | None = None,
    per_page: int = 8,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "gh-topics"
    pushed_since = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    selected_topics: list[str] = []
    excluded_seeds: set[str] = set()

    if seed_repos:
        failed_seeds: list[str] = []
        for raw_seed in seed_repos[:2]:
            seed = validate_github_repo(raw_seed)
            if not seed:
                failed_seeds.append(f"{raw_seed[:40]}:invalid repo format")
                continue
            excluded_seeds.add(seed.lower())
            seed_url = f"https://api.github.com/repos/{seed}"
            meta, st, _, note = http_get_json(seed_url, headers=_gh_headers(seed_url))
            if st != ChannelStatus.FOUND or not isinstance(meta, dict):
                failed_seeds.append(f"{seed}:{note or st.value}")
                continue
            repo_topics = meta.get("topics")
            if not isinstance(repo_topics, list):
                failed_seeds.append(f"{seed}:missing topics array")
                continue
            specific = [t for t in repo_topics if t not in GENERIC_TOPICS]
            chosen = (specific or repo_topics)[:3]
            for t in chosen:
                if t not in selected_topics:
                    selected_topics.append(t)
        selected_topics = selected_topics[:3]
        if not selected_topics:
            if failed_seeds:
                return ChannelRunMeta(channel, "G1", ChannelStatus.UNAVAILABLE.value, note=f"seed repo fetch failed: {'; '.join(failed_seeds)}"), []
            return ChannelRunMeta(channel, "G1", ChannelStatus.CONFIRMED_ZERO.value, note="seed repo has no topics"), []
    elif topics:
        selected_topics = [t.lstrip("topic:").strip().lower() for t in topics if t.strip()][:3]
    else:
        selected_topics = _derive_topic_slugs(query)
        if not selected_topics:
            return ChannelRunMeta(
                channel,
                "G1",
                ChannelStatus.DISABLED.value,
                note="skipped blind multi-word topic guess; pass --seed-repos for topic expansion",
            ), []

    if not selected_topics:
        return ChannelRunMeta(channel, "G1", ChannelStatus.CONFIRMED_ZERO.value, note="no valid topic slugs"), []

    merged: dict[str, dict[str, Any]] = {}
    topic_counts: dict[str, int] = {}
    failed_topics: list[str] = []
    total_received = 0
    positive_total = False

    for topic in selected_topics:
        q = f"topic:{topic} stars:>=50 pushed:>={pushed_since} archived:false"
        url = f"https://api.github.com/search/repositories?q={urllib.parse.quote(q)}&sort=stars&order=desc&per_page={per_page}"
        data, st, _, note = http_get_json(url, headers=_gh_headers(url))
        if st != ChannelStatus.FOUND or not isinstance(data, dict) or not isinstance(data.get("items"), list):
            failed_topics.append(f"{topic}:{note or st.value}")
            continue
        if data.get("incomplete_results"):
            failed_topics.append(f"{topic}:incomplete_results")

        t_count = int(data.get("total_count") or 0)
        topic_counts[topic] = t_count or 1_000_000
        if t_count > 0:
            positive_total = True

        raw_items = data.get("items", [])
        total_received += len(raw_items)
        for repo in raw_items:
            full_name = str(repo.get("full_name") or "")
            if not full_name or full_name.lower() in excluded_seeds:
                continue
            key = str(repo.get("id") or full_name.lower())
            if key not in merged:
                entry = dict(repo)
                entry["_matched_topics"] = [topic]
                merged[key] = entry
            elif topic not in merged[key]["_matched_topics"]:
                merged[key]["_matched_topics"].append(topic)

    if not merged and failed_topics:
        return ChannelRunMeta(channel, "G1", ChannelStatus.UNAVAILABLE.value, note="; ".join(failed_topics)), []

    ordered = sorted(
        merged.values(),
        key=lambda r: (
            -len(r["_matched_topics"]),
            min((topic_counts.get(t, 1_000_000) for t in r["_matched_topics"]), default=1_000_000),
            -(int(r.get("stargazers_count") or 0)),
        ),
    )

    raw_path, sha = archive_json(run_id, channel, {"selected_topics": selected_topics, "items": ordered})
    if not ordered:
        status = ChannelStatus.NONE_FOUND.value if (positive_total or total_received > 0) else ChannelStatus.CONFIRMED_ZERO.value
        return ChannelRunMeta(channel, "G1", status, raw_archive_path=raw_path, raw_sha256=sha), []

    items = [
        EvidenceItem(
            evidence_id=f"ev_topics_{idx}",
            bucket="nextgen" if int(r.get("stargazers_count") or 0) < 300 else "evergreen",
            channel=channel,
            title=r.get("full_name", "unknown"),
            source_url=r.get("html_url", ""),
            version_or_commit=r.get("default_branch", "main"),
            evidence_tier="source_metadata",
            metrics={
                "stars": r.get("stargazers_count", 0),
                "pushed_at": r.get("pushed_at", ""),
                "license": (r.get("license") or {}).get("spdx_id") or "UNKNOWN",
                "matched_topics": r["_matched_topics"],
            },
            content_excerpt=f"{r.get('description') or ''} | via topics: {', '.join(r['_matched_topics'])}"[:excerpt_limit],
        )
        for idx, r in enumerate(ordered, start=1)
    ]
    note = f"partial topic query warnings: {'; '.join(failed_topics)}" if failed_topics else f"topics={','.join(selected_topics)}"
    return (
        ChannelRunMeta(
            channel,
            "G1",
            ChannelStatus.FOUND.value,
            total_fetched=total_received,
            returned_count=len(items),
            raw_archive_path=raw_path,
            raw_sha256=sha,
            note=note,
        ),
        items,
    )


def _fetch_single_repo_pitfalls(
    run_id: str,
    repo_full_name: str,
    keywords: str,
    state: str,
    per_page: int,
    excerpt_limit: int,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    valid_repo = validate_github_repo(repo_full_name)
    if not valid_repo:
        return ChannelRunMeta("gh-pitfalls", "G4", ChannelStatus.UNAVAILABLE.value, note=f"invalid GitHub repo format: {repo_full_name[:60]}"), []
    repo_full_name = valid_repo
    state_q = f"state:{state} " if state in ("open", "closed") else ""
    q = f"repo:{repo_full_name} is:issue {state_q}({keywords})"
    url = f"https://api.github.com/search/issues?q={urllib.parse.quote(q)}&sort=comments&order=desc&per_page={per_page}"
    data, status, _, note = http_get_json(url, headers=_gh_headers(url))
    if status != ChannelStatus.FOUND or not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return ChannelRunMeta("gh-pitfalls", "G4", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "missing items"), []

    slug = _slug(repo_full_name)
    raw_path, sha = archive_json(run_id, f"gh-pitfalls-{slug}", data)
    raw_items = data.get("items", [])
    total = int(data.get("total_count") or len(raw_items))
    incomplete = bool(data.get("incomplete_results"))
    if not raw_items:
        if incomplete:
            return ChannelRunMeta("gh-pitfalls", "G4", ChannelStatus.UNAVAILABLE.value, raw_archive_path=raw_path, raw_sha256=sha, note="incomplete_results=true"), []
        st = ChannelStatus.NONE_FOUND.value if total > 0 else ChannelStatus.CONFIRMED_ZERO.value
        return ChannelRunMeta("gh-pitfalls", "G4", st, total_fetched=total, raw_archive_path=raw_path, raw_sha256=sha), []

    items = [
        EvidenceItem(
            evidence_id=f"ev_pitfall_{slug}_{idx}",
            bucket="pitfalls",
            channel="gh-pitfalls",
            title=f"{repo_full_name}#{iss.get('number')}: {iss.get('title', '')}",
            source_url=iss.get("html_url", ""),
            evidence_tier="community_report",
            metrics={
                "repo": repo_full_name,
                "state": iss.get("state"),
                "state_reason": iss.get("state_reason") or "unknown",
                "comments": iss.get("comments", 0),
                "labels": [lb.get("name", "") for lb in (iss.get("labels") or [])[:3]],
                "updated_at": (iss.get("updated_at") or "")[:10],
            },
            content_excerpt=(iss.get("body") or "")[:excerpt_limit],
        )
        for idx, iss in enumerate(raw_items, start=1)
    ]
    return (
        ChannelRunMeta(
            "gh-pitfalls",
            "G4",
            ChannelStatus.FOUND.value,
            total_fetched=total,
            returned_count=len(items),
            raw_archive_path=raw_path,
            raw_sha256=sha,
            note="incomplete_results=true" if incomplete else "",
        ),
        items,
    )


def collect_github_pitfalls(
    run_id: str,
    repos: str | list[str],
    keywords: str = "memory OR architecture OR abandoned OR breaking OR alternative OR wontfix",
    state: str = "all",
    per_page: int = 8,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    repo_list = [repos] if isinstance(repos, str) else [r for r in repos if r.strip()]
    repo_list = repo_list[:5]
    if not repo_list:
        return ChannelRunMeta("gh-pitfalls", "G4", ChannelStatus.DISABLED.value, note="requires --target-repos"), []

    all_items: list[EvidenceItem] = []
    metas: list[ChannelRunMeta] = []
    notes: list[str] = []
    if len(repo_list) == 1:
        m, its = _fetch_single_repo_pitfalls(run_id, repo_list[0], keywords, state, per_page, excerpt_limit)
        metas.append(m)
        all_items.extend(its)
        notes.append(f"{repo_list[0]}:{m.status}" + (f"({m.note})" if m.note else ""))
    else:
        by_idx: dict[int, tuple[ChannelRunMeta, list[EvidenceItem]]] = {}
        with ThreadPoolExecutor(max_workers=min(5, len(repo_list))) as pool:
            futs = {
                pool.submit(_fetch_single_repo_pitfalls, run_id, repo, keywords, state, per_page, excerpt_limit): idx
                for idx, repo in enumerate(repo_list)
            }
            for fut in as_completed(futs):
                idx = futs[fut]
                repo = repo_list[idx]
                try:
                    by_idx[idx] = fut.result()
                except Exception as exc:
                    by_idx[idx] = (ChannelRunMeta("gh-pitfalls", "G4", ChannelStatus.UNAVAILABLE.value, note=f"{repo}: {str(exc)[:140]}"), [])
        for idx, repo in enumerate(repo_list):
            m, its = by_idx[idx]
            metas.append(m)
            all_items.extend(its)
            notes.append(f"{repo}:{m.status}" + (f"({m.note})" if m.note else ""))

    total_fetched = sum(m.total_fetched for m in metas)
    if all_items:
        agg_status = ChannelStatus.FOUND.value
    elif all(m.status == ChannelStatus.CONFIRMED_ZERO.value for m in metas):
        agg_status = ChannelStatus.CONFIRMED_ZERO.value
    elif any(m.status == ChannelStatus.UNAUTHORIZED.value for m in metas):
        agg_status = ChannelStatus.UNAUTHORIZED.value
    elif any(m.status == ChannelStatus.UNAVAILABLE.value for m in metas):
        agg_status = ChannelStatus.UNAVAILABLE.value
    elif any(m.status == ChannelStatus.NONE_FOUND.value for m in metas):
        agg_status = ChannelStatus.NONE_FOUND.value
    elif any(m.status == ChannelStatus.CONFIRMED_ZERO.value for m in metas):
        agg_status = ChannelStatus.CONFIRMED_ZERO.value
    else:
        agg_status = ChannelStatus.DISABLED.value

    return (
        ChannelRunMeta(
            "gh-pitfalls",
            "G4",
            agg_status,
            total_fetched=total_fetched,
            returned_count=len(all_items),
            raw_archive_path=next((m.raw_archive_path for m in metas if m.raw_archive_path), ""),
            raw_sha256=next((m.raw_sha256 for m in metas if m.raw_sha256), ""),
            note="; ".join(notes),
        ),
        all_items,
    )


def _extract_manifest_section(manifest_name: str, decoded: str) -> str:
    if manifest_name == "package.json":
        try:
            import json as _json

            pkg = _json.loads(decoded)
            subset = {
                k: pkg.get(k)
                for k in ("name", "version", "license", "engines", "dependencies", "peerDependencies")
                if k in pkg
            }
            return _json.dumps(subset, ensure_ascii=False)[:1200]
        except Exception:
            return "\n".join(decoded.splitlines()[:55])[:1200]
    if manifest_name in ("Cargo.toml", "pyproject.toml"):
        lines_out: list[str] = []
        in_sec = False
        sec_re = re.compile(
            r"^\[(package|project|workspace|dependencies|tool\.poetry\.dependencies|project\.dependencies|workspace\.dependencies)"
        )
        for line in decoded.splitlines():
            if line.startswith("["):
                in_sec = bool(sec_re.match(line))
            if in_sec:
                lines_out.append(line)
                if len(lines_out) >= 65:
                    break
        if lines_out:
            return "\n".join(lines_out)[:1200]
    return "\n".join(decoded.splitlines()[:55])[:1200]


def collect_github_inspect(
    run_id: str,
    repo_full_name: str,
    depth: str = DepthLevel.D2.value,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    """G4 4D Project Health Inspection (Maintenance / Adoption / Community Bus Factor / Docs + Manifest)."""
    channel = "gh-inspect"
    valid_repo = validate_github_repo(repo_full_name)
    if not valid_repo:
        return ChannelRunMeta(channel, "G4", ChannelStatus.UNAVAILABLE.value, note=f"invalid GitHub repo format: {repo_full_name[:60]}"), []
    repo_full_name = valid_repo
    repo_url = f"https://api.github.com/repos/{repo_full_name}"
    repo_data, status, _, note = http_get_json(repo_url, headers=_gh_headers(repo_url))
    if status != ChannelStatus.FOUND or not isinstance(repo_data, dict):
        return ChannelRunMeta(channel, "G4", status.value, note=note), []

    # Fetch 4D sub-endpoints in parallel
    rel_url = f"https://api.github.com/repos/{repo_full_name}/releases?per_page=5"
    contrib_url = f"https://api.github.com/repos/{repo_full_name}/contributors?per_page=10"
    tree_url = f"https://api.github.com/repos/{repo_full_name}/contents"
    commits_url = f"https://api.github.com/repos/{repo_full_name}/commits?per_page=8"
    issues_url = f"https://api.github.com/repos/{repo_full_name}/issues?state=all&sort=updated&direction=desc&per_page=15"

    with ThreadPoolExecutor(max_workers=5) as pool:
        f_rel = pool.submit(http_get_json, rel_url, _gh_headers(rel_url), 8.0, True)
        f_contrib = pool.submit(http_get_json, contrib_url, _gh_headers(contrib_url))
        f_tree = pool.submit(http_get_json, tree_url, _gh_headers(tree_url))
        f_commits = pool.submit(http_get_json, commits_url, _gh_headers(commits_url))
        f_issues = pool.submit(http_get_json, issues_url, _gh_headers(issues_url))
        rel_data, rel_status, _, rel_note = f_rel.result()
        contrib_data, contrib_status, _, _ = f_contrib.result()
        tree_data, tree_status, _, _ = f_tree.result()
        commits_data, commits_status, _, _ = f_commits.result()
        issues_data, issues_status, _, _ = f_issues.result()

    # Releases summary (404 -> confirmed-zero)
    releases_summary: list[str] = []
    latest_tag = repo_data.get("default_branch", "main")
    if rel_status == ChannelStatus.FOUND and isinstance(rel_data, list):
        if rel_data:
            latest_tag = str(rel_data[0].get("tag_name") or latest_tag)
            releases_summary = [
                f"{r.get('tag_name', '-')}({(r.get('published_at') or r.get('created_at') or '-')[:10]})"
                for r in rel_data[:5]
            ]
        else:
            rel_note = "confirmed-zero: no formal releases"
    elif rel_status == ChannelStatus.CONFIRMED_ZERO:
        rel_note = "confirmed-zero: no formal releases (404)"
    else:
        rel_note = f"unavailable ({rel_note})"

    # Bus factor summary
    top1_share_pct = None
    top3_share_pct = None
    top_contributors: list[str] = []
    if contrib_status == ChannelStatus.FOUND and isinstance(contrib_data, list) and contrib_data:
        total_c = sum(int(c.get("contributions") or 0) for c in contrib_data)
        top1 = int(contrib_data[0].get("contributions") or 0)
        top3 = sum(int(c.get("contributions") or 0) for c in contrib_data[:3])
        if total_c > 0:
            top1_share_pct = round(top1 * 100.0 / total_c, 1)
            top3_share_pct = round(top3 * 100.0 / total_c, 1)
        top_contributors = [f"{c.get('login', 'anon')}({c.get('contributions', 0)})" for c in contrib_data[:5]]

    # Root docs & manifest
    docs_signals: dict[str, bool] = {}
    manifest_name = ""
    manifest_snippet = ""
    evidence_tier = "official_doc"
    if tree_status == ChannelStatus.FOUND and isinstance(tree_data, list):
        lower_names = {str(e.get("name", "")).lower() for e in tree_data if isinstance(e, dict)}
        docs_signals = {
            "readme": any(n.startswith("readme") for n in lower_names),
            "docs": any(n in ("docs", "doc", "documentation") for n in lower_names),
            "examples": any(n in ("examples", "example", "samples") for n in lower_names),
            "tests": any(n in ("tests", "test") for n in lower_names),
        }
        file_names = {str(e.get("name", "")) for e in tree_data if isinstance(e, dict) and e.get("type") == "file"}
        for candidate in ("Cargo.toml", "pyproject.toml", "package.json", "go.mod"):
            if candidate in file_names:
                manifest_name = candidate
                break

    if manifest_name and depth in (DepthLevel.D2.value, DepthLevel.D3.value):
        m_url = f"https://api.github.com/repos/{repo_full_name}/contents/{manifest_name}"
        file_data, f_status, _, _ = http_get_json(m_url, headers=_gh_headers(m_url))
        if f_status == ChannelStatus.FOUND and isinstance(file_data, dict) and file_data.get("content"):
            try:
                decoded = base64.b64decode(file_data["content"]).decode("utf-8", errors="replace")
                manifest_snippet = _extract_manifest_section(manifest_name, decoded)
                evidence_tier = "source_code"
            except Exception:
                manifest_snippet = ""

    # Recent commits & Issue/PR sample
    recent_commits: list[str] = []
    if commits_status == ChannelStatus.FOUND and isinstance(commits_data, list):
        for cm in commits_data[:5]:
            commit_obj = cm.get("commit") or {}
            c_date = ((commit_obj.get("author") or {}).get("date") or "")[:10]
            c_msg = str(commit_obj.get("message") or "").splitlines()[0][:80]
            recent_commits.append(f"{c_date}: {c_msg}")

    activity_sample: dict[str, Any] = {"status": issues_status.value}
    if issues_status == ChannelStatus.FOUND and isinstance(issues_data, list):
        iss_only = [i for i in issues_data if "pull_request" not in i]
        prs_only = [i for i in issues_data if "pull_request" in i]
        activity_sample = {
            "status": "found",
            "issues_open": sum(1 for i in iss_only if i.get("state") == "open"),
            "issues_closed": sum(1 for i in iss_only if i.get("state") == "closed"),
            "prs_open": sum(1 for i in prs_only if i.get("state") == "open"),
            "prs_closed": sum(1 for i in prs_only if i.get("state") == "closed"),
        }

    slug = _slug(repo_full_name)
    bundle = {
        "repo": repo_data,
        "releases": rel_data,
        "contributors": contrib_data,
        "manifest_name": manifest_name,
        "manifest_snippet": manifest_snippet,
        "commits": commits_data,
        "activity_sample": activity_sample,
    }
    raw_path, sha = archive_json(run_id, f"gh-inspect-{slug}", bundle)

    stars = int(repo_data.get("stargazers_count") or 0)
    forks = int(repo_data.get("forks_count") or 0)
    fork_ratio = round((forks * 100.0 / stars), 1) if stars > 0 else 0.0

    summary_parts = [
        f"archived={repo_data.get('archived', False)}",
        f"stars={stars} forks={forks}({fork_ratio}%)",
        f"pushed={(repo_data.get('pushed_at') or '')[:10]}",
        f"releases={', '.join(releases_summary) if releases_summary else rel_note}",
        f"bus_factor_top1={top1_share_pct}% top3={top3_share_pct}%",
        f"docs={docs_signals or 'unknown'}",
        f"recent_activity={activity_sample}",
    ]
    if manifest_name:
        summary_parts.append(f"manifest[{manifest_name}]: {manifest_snippet}")
    elif tree_status == ChannelStatus.FOUND:
        summary_parts.append("manifest=UNKNOWN")

    item = EvidenceItem(
        evidence_id=f"ev_inspect_{slug}",
        bucket="health",
        channel=channel,
        title=f"{repo_full_name} (4D inspect)",
        source_url=repo_data.get("html_url", ""),
        version_or_commit=latest_tag,
        evidence_tier=evidence_tier,
        metrics={
            "stars": stars,
            "forks": forks,
            "fork_star_ratio_pct": fork_ratio,
            "archived": repo_data.get("archived", False),
            "pushed_at": repo_data.get("pushed_at", ""),
            "created_at": repo_data.get("created_at", ""),
            "license": (repo_data.get("license") or {}).get("spdx_id") or "UNKNOWN",
            "latest_release": latest_tag,
            "releases_recent": releases_summary,
            "top1_contributor_share_pct": top1_share_pct,
            "top3_contributor_share_pct": top3_share_pct,
            "top_contributors": top_contributors,
            "docs_signals": docs_signals,
            "manifest_name": manifest_name,
            "manifest_verified": bool(manifest_snippet),
            "recent_commits": recent_commits[:3],
            "activity_sample": activity_sample,
        },
        content_excerpt=" | ".join(summary_parts)[:excerpt_limit],
    )
    return (
        ChannelRunMeta(
            channel,
            "G4",
            ChannelStatus.FOUND.value,
            total_fetched=1,
            returned_count=1,
            raw_archive_path=raw_path,
            raw_sha256=sha,
        ),
        [item],
    )


def _parse_awesome_entries(markdown_text: str) -> list[dict[str, Any]]:
    lines = markdown_text.splitlines()
    ref_map: dict[str, str] = {}
    ref_re = re.compile(r"^\s*\[([^\]]+)\]:\s*(\S+)")
    for ln in lines:
        m = ref_re.match(ln)
        if m:
            ref_map[m.group(1).strip().lower()] = m.group(2).strip()

    fence: str | None = None
    sections: list[tuple[int, str]] = []
    entries: list[dict[str, Any]] = []
    active = False
    link_re = re.compile(r"\[([^\]]+)\]\(([^)#][^)]*)\)|\[([^\]]+)\]\[([^\]]*)\]", re.IGNORECASE)
    url_re = re.compile(r"https?://[^\s)\]>\"']+")

    for idx, line in enumerate(lines, start=1):
        fence_m = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence_m:
            mark = fence_m.group(1)
            if fence is None:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence):
                fence = None
            active = False
            continue
        if fence is not None:
            continue

        heading_m = re.match(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if heading_m:
            lvl = len(heading_m.group(1))
            title = heading_m.group(2).strip()
            sections = [s for s in sections if s[0] < lvl] + [(lvl, title)]
            active = False
            continue

        if ref_re.match(line):
            active = False
            continue

        link_m = link_re.search(line)
        if link_m:
            label = (link_m.group(1) or link_m.group(3) or "entry").strip()
            href = (link_m.group(2) or "").strip()
            if not href and link_m.group(4) is not None:
                ref_key = (link_m.group(4) or label).strip().lower()
                href = ref_map.get(ref_key, "")
            if not href:
                u_m = url_re.search(line)
                href = u_m.group(0) if u_m else ""
            entries.append(
                {
                    "line": idx,
                    "title": label,
                    "url": href,
                    "section": " > ".join(s[1] for s in sections),
                    "text": line.strip(),
                }
            )
            active = True
        elif active and re.match(r"^ {2,}\S", line) and not re.match(r"^\s*([-+*]|[0-9]+[.)])\s+", line):
            entries[-1]["text"] += " " + line.strip()
        else:
            active = False

    return entries


def collect_awesome_list(
    run_id: str,
    repo: str,
    query: str = "",
    target_path: str = "auto",
    limit: int = 20,
    refresh: bool = False,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "awesome-list"
    if not repo.strip() or "/" not in repo:
        return ChannelRunMeta(channel, "G1", ChannelStatus.DISABLED.value, note="requires awesome repo <owner/repo>"), []
    valid_repo = validate_github_repo(repo)
    if not valid_repo:
        return ChannelRunMeta(channel, "G1", ChannelStatus.UNAVAILABLE.value, note=f"invalid GitHub repo format: {repo[:60]}"), []
    repo = valid_repo

    if target_path == "auto":
        endpoint = f"https://api.github.com/repos/{repo}/readme"
    else:
        clean_path = target_path.strip().lstrip("/")
        if not clean_path or ".." in clean_path.split("/"):
            return ChannelRunMeta(channel, "G1", ChannelStatus.UNAVAILABLE.value, note=f"invalid target_path: {target_path[:60]}"), []
        endpoint = f"https://api.github.com/repos/{repo}/contents/{urllib.parse.quote(clean_path, safe='/')}"

    cache_key = f"awesome_{_slug(repo)}_{_slug(target_path)}"
    payload = None if refresh else load_cached_json(cache_key, max_age_seconds=86400)
    origin = "cache"

    if not (isinstance(payload, dict) and payload.get("encoding") == "base64" and isinstance(payload.get("content"), str)):
        origin = "network"
        payload, status, _, note = http_get_json(endpoint, headers=_gh_headers(endpoint))
        if status != ChannelStatus.FOUND or not isinstance(payload, dict) or not payload.get("content"):
            return ChannelRunMeta(channel, "G1", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "invalid awesome file response"), []
        save_cached_json(cache_key, payload)

    try:
        decoded = base64.b64decode(payload["content"]).decode("utf-8", errors="replace")
    except Exception as exc:
        return ChannelRunMeta(channel, "G1", ChannelStatus.UNAVAILABLE.value, note=f"base64 decode failed: {exc}"), []

    entries = _parse_awesome_entries(decoded)
    raw_path, sha = archive_json(run_id, f"awesome-{_slug(repo)}", {"html_url": payload.get("html_url"), "sha": payload.get("sha"), "entries_count": len(entries)})
    if not entries:
        return ChannelRunMeta(channel, "G1", ChannelStatus.UNAVAILABLE.value, raw_archive_path=raw_path, raw_sha256=sha, note="no markdown entries parsed"), []

    nav_skip_re = re.compile(r"\b(?:contributing|code of conduct|sponsor|donate|back to top|table of contents|license)\b", re.IGNORECASE)
    filtered_entries = [
        e for e in entries
        if not nav_skip_re.search(e["title"])
        and e["title"].strip()
        and not e["title"].lstrip().startswith("![")
    ] or entries

    raw_terms = [t.strip().lower() for t in (query.split("|") if "|" in query else query.split()) if len(t.strip()) >= 2]
    q_toks = tokenize_set(query, drop_stopwords=True) or set(raw_terms)
    if raw_terms:
        scored_matches: list[tuple[float, int, dict[str, Any]]] = []
        for pos, e in enumerate(filtered_entries):
            hay_low = f"{e['section']} {e['text']}".lower()
            title_low = f"{e['title']} {e['section']}".lower()
            term_hits = sum(1 for t in raw_terms if t in hay_low)
            tok_hits = len(q_toks & tokenize_set(hay_low, drop_stopwords=True))
            if term_hits == 0 and tok_hits == 0:
                continue
            title_hits = sum(1 for t in raw_terms if t in title_low)
            scored_matches.append((term_hits * 1.5 + tok_hits + title_hits * 1.2, -pos, e))
        scored_matches.sort(key=lambda tup: (tup[0], tup[1]), reverse=True)
        matches = [tup[2] for tup in scored_matches]
    else:
        matches = filtered_entries

    if not matches:
        return ChannelRunMeta(channel, "G1", ChannelStatus.CONFIRMED_ZERO.value, total_fetched=len(entries), raw_archive_path=raw_path, raw_sha256=sha, note=f"origin={origin}"), []

    items = [
        EvidenceItem(
            evidence_id=f"ev_awesome_{_slug(repo)}_{idx}",
            bucket="alternative",
            channel=channel,
            title=strip_markdown_badges(entry["title"]) or entry["title"],
            source_url=entry["url"] or (payload.get("html_url") or ""),
            version_or_commit=(payload.get("sha") or "")[:12],
            evidence_tier="community_report",
            metrics={"repo": repo, "line": entry["line"], "section": entry["section"], "origin": origin},
            content_excerpt=f"[{entry['section']}] {strip_markdown_badges(entry['text'])}"[:excerpt_limit],
        )
        for idx, entry in enumerate(matches[:limit], start=1)
    ]
    return (
        ChannelRunMeta(
            channel,
            "G1",
            ChannelStatus.FOUND.value,
            total_fetched=len(matches),
            returned_count=len(items),
            raw_archive_path=raw_path,
            raw_sha256=sha,
            note=f"origin={origin} total_entries={len(entries)}",
        ),
        items,
    )


def collect_awesome_diff(
    run_id: str,
    repo: str,
    months: int = 6,
    target_path: str = "README.md",
    limit: int = 10,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    """Track recent commit leads (preferring add* subjects) in an awesome-list repo without fetching full diffs."""
    channel = "awesome-diff"
    if not repo.strip() or "/" not in repo:
        return ChannelRunMeta(channel, "G1", ChannelStatus.DISABLED.value, note="requires awesome repo <owner/repo>"), []
    valid_repo = validate_github_repo(repo)
    if not valid_repo:
        return ChannelRunMeta(channel, "G1", ChannelStatus.UNAVAILABLE.value, note=f"invalid GitHub repo format: {repo[:60]}"), []
    repo = valid_repo

    since_date = (dt.date.today() - dt.timedelta(days=max(1, months) * 30)).isoformat() + "T00:00:00Z"
    path_q = f"&path={urllib.parse.quote(target_path)}" if target_path else ""
    url = f"https://api.github.com/repos/{repo}/commits?since={urllib.parse.quote(since_date)}{path_q}&per_page=30"
    data, status, _, note = http_get_json(url, headers=_gh_headers(url))
    if status != ChannelStatus.FOUND or not isinstance(data, list):
        return ChannelRunMeta(channel, "G1", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "expected commit array"), []

    slug = _slug(repo)
    raw_path, sha = archive_json(run_id, f"awesome-diff-{slug}", data)
    if not data:
        return ChannelRunMeta(channel, "G1", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha, note=f"no commits since {since_date[:10]}"), []

    add_re = re.compile(r"(^|[:/\s_-])add(ed|ing|s)?\b", re.IGNORECASE)
    add_commits = [
        c for c in data
        if isinstance(c, dict) and add_re.search(str(((c.get("commit") or {}).get("message") or "")).splitlines()[0])
    ]
    pool = add_commits or [c for c in data if isinstance(c, dict)]
    mode_note = "add_leads" if add_commits else "all_commits_fallback"

    grouped: dict[str, dict[str, Any]] = {}
    for cm in pool:
        commit_obj = cm.get("commit") or {}
        subject = str(commit_obj.get("message") or "").splitlines()[0].strip()
        if not subject:
            continue
        group_key = re.sub(r" [0-9a-f]{7,40}$", "", subject)
        date_str = str((commit_obj.get("author") or {}).get("date") or "")
        existing = grouped.get(group_key)
        if existing is None:
            grouped[group_key] = {"subject": subject[:120], "date": date_str, "url": cm.get("html_url") or "", "sha": str(cm.get("sha") or "")[:12], "duplicates": 1}
        else:
            existing["duplicates"] += 1
            if date_str > existing["date"]:
                existing["date"] = date_str
                existing["url"] = cm.get("html_url") or existing["url"]
                existing["sha"] = str(cm.get("sha") or "")[:12]

    ordered = sorted(grouped.values(), key=lambda r: r["date"], reverse=True)[: max(1, min(limit, 30))]
    parents = data[-1].get("parents") if isinstance(data[-1], dict) else []
    compare_base = str(parents[0].get("sha") or "") if parents and isinstance(parents[0], dict) else ""
    compare_head = str(data[0].get("sha") or "") if isinstance(data[0], dict) else ""
    compare_url = f"https://github.com/{repo}/compare/{compare_base[:12]}...{compare_head[:12]}" if compare_base and compare_head else ""
    is_generated = any(
        "build markdown from" in str(((c.get("commit") or {}).get("message") or "")).lower()
        for c in data
        if isinstance(c, dict)
    )

    items = [
        EvidenceItem(
            evidence_id=f"ev_awdiff_{slug}_{idx}",
            bucket="nextgen",
            channel=channel,
            title=entry["subject"],
            source_url=entry["url"] or compare_url,
            version_or_commit=entry["sha"],
            evidence_tier="community_report",
            metrics={
                "repo": repo,
                "date": entry["date"][:10],
                "duplicates": entry["duplicates"],
                "compare_url": compare_url,
                "generated_readme": is_generated,
            },
            content_excerpt=(
                f"{repo} ({entry['date'][:10]}): {entry['subject']}"
                + (f" (x{entry['duplicates']})" if entry["duplicates"] > 1 else "")
            )[:excerpt_limit],
        )
        for idx, entry in enumerate(ordered, start=1)
    ]
    note_parts = [mode_note, f"since={since_date[:10]}", f"sampled={len(data)}"]
    if is_generated:
        note_parts.append("generated_readme_check_source_repo")
    if compare_url:
        note_parts.append(f"compare={compare_url}")
    return (
        ChannelRunMeta(channel, "G1", ChannelStatus.FOUND.value, total_fetched=len(data), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha, note="; ".join(note_parts)),
        items,
    )
