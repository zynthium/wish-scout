"""G5 Collector: arXiv Atom API and Context7 v2 REST search/docs."""
from __future__ import annotations

import os
import re
import urllib.parse
import xml.etree.ElementTree as ET

from cli.collectors.base import http_get_json, http_get_text, scoped_headers
from cli.schemas import ChannelRunMeta, ChannelStatus, EvidenceItem
from cli.storage.raw_archive import archive_json

ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}


def _build_arxiv_search_query(query: str) -> str:
    q = query.strip()
    if re.search(r"\b(all|ti|au|abs|cat|id|submittedDate|lastUpdatedDate):", q):
        return q
    if re.search(r"(?:^|\s)(AND|OR|ANDNOT)(?:\s|$)", q) or "(" in q or ")" in q:
        return q
    if '"' in q:
        return f"all:{q}"
    terms = [t for t in q.split() if t]
    return " AND ".join(f"all:{t}" for t in terms[:5])


def _fetch_arxiv_entries(search_q: str, max_results: int) -> tuple[list[ET.Element] | None, ChannelStatus, str]:
    url = (
        f"https://export.arxiv.org/api/query?search_query={urllib.parse.quote(search_q)}"
        f"&sortBy=relevance&sortOrder=descending&max_results={max_results}"
    )
    raw_xml, status, _, note = http_get_text(url, headers={"Accept": "application/atom+xml"})
    if status != ChannelStatus.FOUND or not raw_xml:
        return None, status, note
    try:
        root = ET.fromstring(raw_xml)
    except Exception as exc:
        return None, ChannelStatus.UNAVAILABLE, f"XML parse error: {exc}"
    return root.findall("atom:entry", ATOM_NS), ChannelStatus.FOUND, ""


def collect_arxiv(
    run_id: str,
    query: str,
    max_results: int = 6,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "arxiv"
    search_q = _build_arxiv_search_query(query)
    if not search_q:
        return ChannelRunMeta(channel, "G5", ChannelStatus.CONFIRMED_ZERO.value), []

    entries, status, note = _fetch_arxiv_entries(search_q, max_results)
    if status != ChannelStatus.FOUND or entries is None:
        return ChannelRunMeta(channel, "G5", status.value, note=note), []

    relaxed_note = ""
    plain_terms = [t for t in query.split() if len(t) >= 3]
    is_plain = not re.search(r"\b(?:all|ti|au|abs|cat|id|AND|OR|ANDNOT)\b|[()\"]", query)
    if not entries and is_plain and len(plain_terms) > 3:
        core_terms = sorted(plain_terms, key=len, reverse=True)[:3]
        fallback_q = " AND ".join(f"all:{t}" for t in core_terms)
        fb_entries, fb_status, _ = _fetch_arxiv_entries(fallback_q, max_results)
        if fb_status == ChannelStatus.FOUND and fb_entries:
            entries = fb_entries
            relaxed_note = f"relaxed_query={' '.join(core_terms)}"
    items: list[EvidenceItem] = []
    parsed_dump = []
    seen_ids: set[str] = set()

    for entry in entries:
        link = (entry.findtext("atom:id", "", ATOM_NS) or "").strip()
        if link.startswith("http://arxiv.org/api/errors") or link.startswith("https://arxiv.org/api/errors"):
            err_msg = (entry.findtext("atom:summary", "", ATOM_NS) or "").strip()
            return ChannelRunMeta(channel, "G5", ChannelStatus.UNAVAILABLE.value, note=f"arXiv API error: {err_msg}"), []
        if link and link in seen_ids:
            continue
        if link:
            seen_ids.add(link)

        title = re.sub(r"\s+", " ", (entry.findtext("atom:title", "", ATOM_NS) or "")).strip()
        summary = re.sub(r"\s+", " ", (entry.findtext("atom:summary", "", ATOM_NS) or "")).strip()
        published = (entry.findtext("atom:published", "", ATOM_NS) or "").strip()
        categories = [c.attrib.get("term", "") for c in entry.findall("atom:category", ATOM_NS) if c.attrib.get("term")]

        parsed_dump.append({"title": title, "id": link, "published": published[:10], "categories": categories})
        items.append(
            EvidenceItem(
                evidence_id=f"ev_arxiv_{len(items) + 1}",
                bucket="academic",
                channel=channel,
                title=title or link,
                source_url=link,
                version_or_commit=published[:10],
                evidence_tier="community_report",
                metrics={"published": published[:10], "categories": categories, "peer_reviewed": False},
                content_excerpt=summary[:excerpt_limit],
            )
        )

    raw_path, sha = archive_json(run_id, channel, parsed_dump)
    if not items:
        return ChannelRunMeta(channel, "G5", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []
    return ChannelRunMeta(channel, "G5", ChannelStatus.FOUND.value, total_fetched=len(items), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha, note=relaxed_note), items


def collect_context7(
    run_id: str,
    query: str,
    library_name: str = "",
    library_id: str = "",
    limit: int = 5,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "context7"
    api_key = os.environ.get("CONTEXT7_API_KEY", "").strip()

    if library_id.strip():
        lib_id = library_id.strip()
        url = (
            f"https://context7.com/api/v2/context?libraryId={urllib.parse.quote(lib_id)}"
            f"&query={urllib.parse.quote(query)}&type=json"
        )
        data, status, _, note = http_get_json(url, headers=scoped_headers(url, context7_key=api_key))
        if status != ChannelStatus.FOUND or not isinstance(data, dict):
            return ChannelRunMeta(channel, "G5", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "invalid Context7 context response"), []

        code_snips = data.get("codeSnippets")
        info_snips = data.get("infoSnippets")
        if not isinstance(code_snips, list) or not isinstance(info_snips, list):
            return ChannelRunMeta(channel, "G5", ChannelStatus.UNAVAILABLE.value, note="invalid Context7 v2 context schema"), []

        raw_path, sha = archive_json(run_id, f"context7-docs-{re.sub(r'[^A-Za-z0-9._-]+', '_', lib_id)}", data)
        items: list[EvidenceItem] = []
        for s in code_snips:
            if not isinstance(s, dict):
                continue
            code_blocks = [
                f"```{c.get('language', '')}\n{c.get('code', '')}\n```"
                for c in (s.get("codeList") or [])
                if isinstance(c, dict)
            ]
            body = f"{s.get('codeDescription') or ''}\n" + "\n".join(code_blocks)
            items.append(
                EvidenceItem(
                    evidence_id=f"ev_c7_doc_{len(items) + 1}",
                    bucket="docs",
                    channel=channel,
                    title=str(s.get("codeTitle") or lib_id),
                    source_url=str(s.get("codeId") or f"https://context7.com{lib_id}"),
                    evidence_tier="official_doc",
                    metrics={"library_id": lib_id, "kind": "code"},
                    content_excerpt=body.strip()[:excerpt_limit],
                )
            )
            if len(items) >= limit:
                break
        if len(items) < limit:
            for s in info_snips:
                if not isinstance(s, dict):
                    continue
                items.append(
                    EvidenceItem(
                        evidence_id=f"ev_c7_doc_{len(items) + 1}",
                        bucket="docs",
                        channel=channel,
                        title=str(s.get("breadcrumb") or "Documentation"),
                        source_url=str(s.get("pageId") or f"https://context7.com{lib_id}"),
                        evidence_tier="official_doc",
                        metrics={"library_id": lib_id, "kind": "info"},
                        content_excerpt=str(s.get("content") or "")[:excerpt_limit],
                    )
                )
                if len(items) >= limit:
                    break
        if not items:
            return ChannelRunMeta(channel, "G5", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []
        return ChannelRunMeta(channel, "G5", ChannelStatus.FOUND.value, total_fetched=len(code_snips) + len(info_snips), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha), items

    lib_q = library_name.strip() or (query.strip().split()[0] if query.strip() else "")
    if not lib_q:
        return ChannelRunMeta(channel, "G5", ChannelStatus.CONFIRMED_ZERO.value, note="empty libraryName"), []

    url = (
        f"https://context7.com/api/v2/libs/search?libraryName={urllib.parse.quote(lib_q)}"
        f"&query={urllib.parse.quote(query)}"
    )
    data, status, _, note = http_get_json(url, headers=scoped_headers(url, context7_key=api_key))
    if status != ChannelStatus.FOUND:
        return ChannelRunMeta(channel, "G5", status.value, note=note), []

    if isinstance(data, list):
        results = data
    elif isinstance(data, dict) and isinstance(data.get("results"), list):
        results = data["results"]
    else:
        return ChannelRunMeta(channel, "G5", ChannelStatus.UNAVAILABLE.value, note="invalid Context7 v2 search schema"), []

    raw_path, sha = archive_json(run_id, channel, data)
    if not results:
        return ChannelRunMeta(channel, "G5", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    items = [
        EvidenceItem(
            evidence_id=f"ev_c7_{idx}",
            bucket="docs",
            channel=channel,
            title=str(r.get("title") or r.get("id") or "unknown"),
            source_url=f"https://context7.com{r.get('id', '')}" if str(r.get("id", "")).startswith("/") else "",
            version_or_commit=str((r.get("lastUpdateDate") or "")[:10]),
            evidence_tier="official_doc",
            metrics={
                "library_id": r.get("id"),
                "snippets": r.get("totalSnippets", 0),
                "trust_score": r.get("trustScore"),
                "versions": (r.get("versions") or [])[:5],
            },
            content_excerpt=(r.get("description") or f"versions: {', '.join(r.get('versions') or [])}")[:excerpt_limit],
        )
        for idx, r in enumerate(results[:limit], start=1)
        if isinstance(r, dict)
    ]
    return ChannelRunMeta(channel, "G5", ChannelStatus.FOUND.value, total_fetched=len(results), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha), items
