"""G2/G3/G4 Collector: selfh.st, HN Show/Pitfalls, Lobste.rs (opt-in), MCP Registry, HF, ModelScope."""
from __future__ import annotations

import datetime as dt
import html
import re
import time
import urllib.parse
from typing import Any

from cli.collectors.base import http_get_json, http_put_json
from cli.schemas import ChannelRunMeta, ChannelStatus, EvidenceItem
from cli.storage.cache import load_cached_json, save_cached_json
from cli.storage.raw_archive import archive_json


def _clean_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<blockquote[^>]*>", " [quote] ", raw, flags=re.IGNORECASE)
    text = re.sub(r"</blockquote>", " [/quote] ", text, flags=re.IGNORECASE)
    text = re.sub(r"</?(?:p|div|li|br|pre)(?:\s[^>]*)?/?>", " / ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]*>", "", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _months_ago_epoch(months: int) -> int:
    return int(time.time() - months * 30 * 86400)


def collect_hn(
    run_id: str,
    query: str,
    mode: str = "pitfalls",
    months: int = 12,
    min_points: int = 15,
    hits: int = 8,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    epoch = _months_ago_epoch(months)
    if mode == "show":
        channel, group, bucket, tags = "hn-show", "G2", "alternative", "show_hn"
        nf = f"created_at_i>{epoch},points>{min_points}"
        extra = ""
    else:
        channel, group, bucket, tags = "hn-pitfalls", "G4", "pitfalls", "comment"
        nf = f"created_at_i>{epoch}"
        extra = "&attributesToSnippet=comment_text:45&snippetEllipsisText=%E2%80%A6"

    url = (
        f"https://hn.algolia.com/api/v1/search?query={urllib.parse.quote(query)}"
        f"&tags={tags}&numericFilters={urllib.parse.quote(nf)}&hitsPerPage={hits}{extra}"
    )
    data, status, _, note = http_get_json(url)
    if status != ChannelStatus.FOUND or not isinstance(data, dict) or not isinstance(data.get("hits"), list):
        return ChannelRunMeta(channel, group, status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "missing hits array"), []

    raw_path, sha = archive_json(run_id, channel, data)
    raw_hits = data.get("hits", [])
    if not raw_hits:
        return ChannelRunMeta(channel, group, ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    seen: set[str] = set()
    items: list[EvidenceItem] = []
    for h in raw_hits:
        oid = str(h.get("objectID") or "")
        if oid and oid in seen:
            continue
        if oid:
            seen.add(oid)
        if mode == "show":
            body = _clean_html(h.get("story_text") or h.get("title") or "")
        else:
            snippet = ((h.get("_snippetResult") or {}).get("comment_text") or {}).get("value") or ""
            full_comment = _clean_html(h.get("comment_text") or "")
            if full_comment and len(full_comment) <= excerpt_limit:
                body = full_comment
            elif snippet:
                body = f"{_clean_html(snippet)} [truncated; open source]"
            else:
                body = full_comment or _clean_html(h.get("title") or "")

        items.append(
            EvidenceItem(
                evidence_id=f"ev_{channel.replace('-', '_')}_{len(items) + 1}",
                bucket=bucket,
                channel=channel,
                title=h.get("title") or h.get("story_title") or f"HN {oid}",
                source_url=h.get("url") or f"https://news.ycombinator.com/item?id={oid}",
                evidence_tier="community_report",
                metrics={
                    "author": h.get("author", ""),
                    "points": h.get("points"),
                    "story_id": h.get("story_id"),
                    "parent_id": h.get("parent_id"),
                    "created_at": (h.get("created_at") or "")[:10],
                },
                content_excerpt=body[:excerpt_limit],
            )
        )
    return ChannelRunMeta(channel, group, ChannelStatus.FOUND.value, total_fetched=int(data.get("nbHits") or len(items)), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha), items


def collect_lobsters(run_id: str, tag: str, limit: int = 8, excerpt_limit: int = 1200) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "lobsters"
    slug = tag.strip().lower().split()[0] if tag.strip() else "programming"
    url = f"https://lobste.rs/t/{urllib.parse.quote(slug)}.json"
    data, status, _, note = http_get_json(url)
    if status != ChannelStatus.FOUND or not isinstance(data, list):
        return ChannelRunMeta(channel, "G4", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "expected story array"), []

    raw_path, sha = archive_json(run_id, channel, data[:limit])
    if not data:
        return ChannelRunMeta(channel, "G4", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    items = [
        EvidenceItem(
            evidence_id=f"ev_lobsters_{idx}",
            bucket="pitfalls",
            channel=channel,
            title=s.get("title", "unknown"),
            source_url=s.get("comments_url") or s.get("url") or "",
            evidence_tier="community_report",
            metrics={"score": s.get("score"), "comment_count": s.get("comment_count")},
            content_excerpt=(s.get("description_plain") or s.get("title") or "")[:excerpt_limit],
        )
        for idx, s in enumerate(data[:limit], start=1)
    ]
    return ChannelRunMeta(channel, "G4", ChannelStatus.FOUND.value, total_fetched=len(data), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha), items


def collect_mcp_registry(run_id: str, query: str, limit: int = 8, excerpt_limit: int = 1200) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "mcp-registry"
    q_clean = query.strip()
    if len(q_clean) < 3:
        return ChannelRunMeta(channel, "G3", ChannelStatus.DISABLED.value, note="Official MCP Registry requires query >= 3 chars"), []

    url = f"https://registry.modelcontextprotocol.io/v0.1/servers?search={urllib.parse.quote(q_clean)}&version=latest&limit={limit}"
    data, status, _, note = http_get_json(url)
    if status != ChannelStatus.FOUND or not isinstance(data, dict) or not isinstance(data.get("servers"), list):
        return ChannelRunMeta(channel, "G3", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "missing servers array"), []

    raw_path, sha = archive_json(run_id, channel, data)
    servers = data.get("servers", [])
    if not servers:
        return ChannelRunMeta(channel, "G3", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    seen: set[tuple[str, str]] = set()
    items: list[EvidenceItem] = []
    for entry in servers:
        srv = entry.get("server", entry) if isinstance(entry, dict) else {}
        name = str(srv.get("name") or "unknown")
        ver = str(srv.get("version") or "")
        key = (name, ver)
        if key in seen:
            continue
        seen.add(key)

        deploy_parts = []
        for p in srv.get("packages") or []:
            if isinstance(p, dict):
                t = (p.get("transport") or {}).get("type", "unknown")
                deploy_parts.append(f"package:{p.get('registryType', 'unknown')}:{p.get('identifier', 'unknown')} transport={t}")
        for rem in srv.get("remotes") or []:
            if isinstance(rem, dict):
                deploy_parts.append(f"remote:{rem.get('type', 'unknown')}")

        remotes = srv.get("remotes") or []
        remote_url = remotes[0].get("url", "") if remotes and isinstance(remotes[0], dict) else ""
        src_url = (srv.get("repository") or {}).get("url") or srv.get("websiteUrl") or remote_url or ""

        desc = srv.get("description") or ""
        deploy_str = "; ".join(deploy_parts)
        excerpt = f"{desc} | deployment: {deploy_str}" if deploy_str else desc
        items.append(
            EvidenceItem(
                evidence_id=f"ev_mcp_{len(items) + 1}",
                bucket="nextgen",
                channel=channel,
                title=name,
                source_url=src_url,
                version_or_commit=ver,
                evidence_tier="source_metadata",
                metrics={"deployment": deploy_parts},
                content_excerpt=excerpt[:excerpt_limit],
            )
        )
    next_cursor = ((data.get("metadata") or {}).get("nextCursor") or "")
    run_note = f"nextCursor={next_cursor}" if next_cursor else ""
    return ChannelRunMeta(channel, "G3", ChannelStatus.FOUND.value, total_fetched=len(servers), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha, note=run_note), items


def collect_hf(
    run_id: str,
    query: str,
    kind: str = "models",
    limit: int = 8,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "hf"
    kind_norm = (kind or "models").strip().lower()
    if kind_norm not in ("models", "datasets", "spaces", "papers"):
        return ChannelRunMeta(channel, "G3", ChannelStatus.UNAVAILABLE.value, note=f"unsupported hf kind: {kind}"), []

    if kind_norm == "papers":
        date_mode = bool(re.match(r"^\d{4}-\d{2}-\d{2}$", query.strip()))
        url = (
            f"https://huggingface.co/api/daily_papers?date={query.strip()}&limit={limit}"
            if date_mode
            else "https://huggingface.co/api/daily_papers?limit=30"
        )
        data, status, _, note = http_get_json(url)
        if status != ChannelStatus.FOUND or not isinstance(data, list):
            return ChannelRunMeta(channel, "G3", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "expected papers array"), []
        raw_path, sha = archive_json(run_id, f"hf-{kind_norm}", data)
        kw = "" if date_mode else query.strip().lower()
        seen_ids: set[str] = set()
        items: list[EvidenceItem] = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            paper = entry.get("paper") or {}
            pid = str(paper.get("id") or entry.get("id") or "")
            title = str(entry.get("title") or paper.get("title") or "")
            summary = str(paper.get("summary") or entry.get("summary") or "")
            if kw and kw not in f"{title} {summary}".lower():
                continue
            if pid and pid in seen_ids:
                continue
            if pid:
                seen_ids.add(pid)
            items.append(
                EvidenceItem(
                    evidence_id=f"ev_hf_paper_{len(items) + 1}",
                    bucket="academic",
                    channel=channel,
                    title=title or pid,
                    source_url=f"https://huggingface.co/papers/{pid}" if pid else "",
                    version_or_commit=str(entry.get("publishedAt") or "")[:10],
                    evidence_tier="official_doc",
                    metrics={"upvotes": paper.get("upvotes", 0), "github_repo": paper.get("githubRepo", "")},
                    content_excerpt=summary[:excerpt_limit],
                )
            )
            if len(items) >= limit:
                break
        if not items:
            return ChannelRunMeta(channel, "G3", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []
        return ChannelRunMeta(channel, "G3", ChannelStatus.FOUND.value, total_fetched=len(data), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha), items

    sort_col = "likes" if kind_norm == "spaces" else "downloads"
    expand = "&expand%5B%5D=lastModified&expand%5B%5D=likes&expand%5B%5D=tags"
    if kind_norm != "spaces":
        expand += "&expand%5B%5D=downloads"
    if kind_norm == "models":
        expand += "&expand%5B%5D=pipeline_tag"
    elif kind_norm == "spaces":
        expand += "&expand%5B%5D=sdk"

    url = f"https://huggingface.co/api/{kind_norm}?search={urllib.parse.quote(query)}&sort={sort_col}&direction=-1&limit={limit}{expand}"
    data, status, _, note = http_get_json(url)
    if status != ChannelStatus.FOUND or not isinstance(data, list):
        return ChannelRunMeta(channel, "G3", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "expected array"), []

    raw_path, sha = archive_json(run_id, f"hf-{kind_norm}", data)
    if not data:
        return ChannelRunMeta(channel, "G3", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    base_url = "https://huggingface.co"
    if kind_norm == "datasets":
        base_url = "https://huggingface.co/datasets"
    elif kind_norm == "spaces":
        base_url = "https://huggingface.co/spaces"

    seen: set[str] = set()
    items = []
    for m in data:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or "unknown")
        if mid in seen:
            continue
        seen.add(mid)
        items.append(
            EvidenceItem(
                evidence_id=f"ev_hf_{len(items) + 1}",
                bucket="nextgen",
                channel=channel,
                title=mid,
                source_url=f"{base_url}/{mid}",
                version_or_commit=str(m.get("lastModified") or "")[:10],
                evidence_tier="source_metadata",
                metrics={
                    "kind": kind_norm,
                    "downloads": m.get("downloads"),
                    "likes": m.get("likes"),
                    "pipeline_tag": m.get("pipeline_tag") or m.get("sdk"),
                },
                content_excerpt=f"tags: {', '.join((m.get('tags') or [])[:10])}"[:excerpt_limit],
            )
        )
    return ChannelRunMeta(channel, "G3", ChannelStatus.FOUND.value, total_fetched=len(data), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha), items


def collect_modelscope(
    run_id: str,
    query: str,
    kind: str = "models",
    limit: int = 8,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "modelscope"
    kind_norm = (kind or "models").strip().lower()
    if kind_norm not in ("models", "datasets", "mcp"):
        return ChannelRunMeta(channel, "G3", ChannelStatus.UNAVAILABLE.value, note=f"unsupported modelscope kind: {kind}"), []

    enc_q = urllib.parse.quote(query)
    if kind_norm == "models":
        url = f"https://modelscope.cn/openapi/v1/models?search={enc_q}&page_size={limit}"
        data, status, _, note = http_get_json(url)
    elif kind_norm == "datasets":
        url = f"https://modelscope.cn/openapi/v1/datasets?search={enc_q}&page_size={limit}"
        data, status, _, note = http_get_json(url)
    else:
        url = "https://modelscope.cn/openapi/v1/mcp/servers"
        data, status, _, note = http_put_json(url, {"search": query, "page_number": 1, "page_size": limit})

    if status != ChannelStatus.FOUND or not isinstance(data, dict) or data.get("success") is False:
        return ChannelRunMeta(channel, "G3", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "invalid ModelScope response"), []

    payload_data = data.get("data") or {}
    list_key = {"models": "models", "datasets": "datasets", "mcp": "mcp_server_list"}[kind_norm]
    records = payload_data.get(list_key) if isinstance(payload_data, dict) else None
    if not isinstance(records, list):
        return ChannelRunMeta(channel, "G3", ChannelStatus.UNAVAILABLE.value, note=f"missing data.{list_key} array"), []

    raw_path, sha = archive_json(run_id, f"modelscope-{kind_norm}", data)
    if not records:
        return ChannelRunMeta(channel, "G3", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    seen: set[str] = set()
    items: list[EvidenceItem] = []
    for entry in records[:limit]:
        if not isinstance(entry, dict):
            continue
        rid = str(entry.get("id") or "")
        if rid and rid in seen:
            continue
        if rid:
            seen.add(rid)
        if kind_norm == "mcp":
            locales = entry.get("locales") or {}
            en_name = (locales.get("en") or {}).get("name") if isinstance(locales, dict) else ""
            title = entry.get("chinese_name") or entry.get("name") or en_name or rid
            src_url = f"https://modelscope.cn/mcp/servers/{rid}"
            excerpt = entry.get("description") or ""
            metrics: dict[str, Any] = {"kind": "mcp", "view_count": entry.get("view_count", 0)}
            updated = ""
        elif kind_norm == "datasets":
            title = rid or entry.get("display_name") or "unknown"
            src_url = f"https://modelscope.cn/datasets/{rid}"
            excerpt = entry.get("display_name") or entry.get("description") or ""
            metrics = {"kind": "datasets", "downloads": entry.get("downloads", 0), "likes": entry.get("likes", 0), "license": entry.get("license", "unknown")}
            updated = str(entry.get("last_modified") or "")[:10]
        else:
            title = rid or "unknown"
            src_url = f"https://modelscope.cn/models/{rid}"
            tasks = ", ".join(str(t) for t in (entry.get("tasks") or []))
            excerpt = f"tasks: {tasks}" if tasks else (entry.get("description") or "")
            metrics = {"kind": "models", "downloads": entry.get("downloads", 0), "likes": entry.get("likes", 0), "license": entry.get("license", "unknown")}
            updated = str(entry.get("last_modified") or "")[:10]

        items.append(
            EvidenceItem(
                evidence_id=f"ev_ms_{len(items) + 1}",
                bucket="nextgen",
                channel=channel,
                title=str(title),
                source_url=src_url,
                version_or_commit=updated,
                evidence_tier="source_metadata",
                metrics=metrics,
                content_excerpt=str(excerpt)[:excerpt_limit],
            )
        )
    total = payload_data.get("total_count") or payload_data.get("total") or len(records)
    return ChannelRunMeta(channel, "G3", ChannelStatus.FOUND.value, total_fetched=int(total), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha), items


def _build_tag_map(raw_tags: Any) -> dict[str, str]:
    if isinstance(raw_tags, dict):
        return {str(k): str(v.get("name") if isinstance(v, dict) else v) for k, v in raw_tags.items()}
    if isinstance(raw_tags, list):
        return {str(t.get("id")): str(t.get("name") or "") for t in raw_tags if isinstance(t, dict) and "id" in t}
    return {}


def collect_selfhst(run_id: str, query: str, limit: int = 8, excerpt_limit: int = 1200) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "selfhst"
    directory = load_cached_json("selfhst_software_v2", max_age_seconds=86400)
    if directory is None:
        data, status, _, note = http_get_json("https://r2.selfh.st/directory/software.json")
        if status != ChannelStatus.FOUND:
            return ChannelRunMeta(channel, "G2", status.value, note=note), []
        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            return ChannelRunMeta(channel, "G2", ChannelStatus.UNAVAILABLE.value, note="invalid selfh.st schema: expected object with entries list"), []
        directory = data
        save_cached_json("selfhst_software_v2", directory)

    if not isinstance(directory, dict) or not isinstance(directory.get("entries"), list):
        return ChannelRunMeta(channel, "G2", ChannelStatus.UNAVAILABLE.value, note="invalid cached selfh.st schema"), []

    entries = directory.get("entries") or []
    tag_map = _build_tag_map(directory.get("tags"))
    alt_map = directory.get("alternatives") if isinstance(directory.get("alternatives"), dict) else {}

    tokens = [t.lower() for t in query.split() if len(t) >= 2]
    matches: list[tuple[dict[str, Any], list[str], list[str]]] = []
    for app in entries:
        if not isinstance(app, dict):
            continue
        raw_tags = app.get("tags") or []
        tag_names = [tag_map.get(str(t), str(t)) for t in raw_tags]
        raw_alts = app.get("alternatives") or []
        alt_names = [
            str((alt_map.get(str(a)) or {}).get("name") if isinstance(alt_map.get(str(a)), dict) else (alt_map.get(str(a)) or a))
            for a in raw_alts
        ]
        haystack = " ".join(
            [
                str(app.get("name") or ""),
                str(app.get("description") or ""),
                " ".join(tag_names),
                " ".join(alt_names),
            ]
        ).lower()
        if not tokens or all(tok in haystack for tok in tokens) or (len(tokens) > 1 and any(tok in haystack for tok in tokens)):
            # Prefer exact all-token match; keep score ordering later
            matches.append((app, tag_names, alt_names))

    # Sort all-token matches before partial matches
    if tokens:
        matches.sort(
            key=lambda tup: sum(
                1
                for tok in tokens
                if tok in f"{tup[0].get('name', '')} {tup[0].get('description', '')} {' '.join(tup[1])} {' '.join(tup[2])}".lower()
            ),
            reverse=True,
        )

    raw_path, sha = archive_json(run_id, channel, [m[0] for m in matches[:limit]])
    if not matches:
        return ChannelRunMeta(channel, "G2", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    items = []
    for idx, (app, tag_names, alt_names) in enumerate(matches[:limit], start=1):
        desc = str(app.get("description") or "")
        if alt_names:
            desc = f"{desc} | alternatives: {', '.join(alt_names)}"
        items.append(
            EvidenceItem(
                evidence_id=f"ev_selfhst_{idx}",
                bucket="alternative",
                channel=channel,
                title=str(app.get("name") or "unknown"),
                source_url=str(app.get("source") or app.get("website") or ""),
                evidence_tier="source_metadata",
                metrics={"tags": tag_names, "alternatives": alt_names},
                content_excerpt=desc[:excerpt_limit],
            )
        )
    return ChannelRunMeta(channel, "G2", ChannelStatus.FOUND.value, total_fetched=len(matches), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha), items
