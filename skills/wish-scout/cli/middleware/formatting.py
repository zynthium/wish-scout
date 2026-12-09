"""Compact token-efficient rendering for curated evidence, plans, and preflight checks."""
from __future__ import annotations

import re
from typing import Any

from cli.schemas import CuratedEvidence, CuratedItem


def _strip_untrusted(text: str) -> str:
    s = (text or "").strip()
    if s.startswith("<untrusted_external_data>"):
        s = s[len("<untrusted_external_data>") :]
    if s.endswith("</untrusted_external_data>"):
        s = s[: -len("</untrusted_external_data>")]
    return re.sub(r"\s+", " ", s).strip()


def _fmt_num(val: Any) -> str:
    if isinstance(val, bool) or val is None or val == "UNKNOWN":
        return "-"
    if isinstance(val, (int, float)):
        if val >= 1_000_000:
            return f"{val / 1_000_000:.1f}M"
        if val >= 1_000:
            return f"{val / 1_000:.1f}k"
        return str(int(val)) if float(val).is_integer() else f"{val:.1f}"
    return str(val)


def _compact_item_line(item: CuratedItem, phase: str) -> str:
    m = item.metrics or {}
    ch = item.channel
    tags: list[str] = []

    if "stars" in m and ch != "gh-inspect":
        tags.append(f"★{_fmt_num(m.get('stars'))}")
    if "weekly_downloads" in m:
        tags.append(f"dl/w:{_fmt_num(m.get('weekly_downloads'))}")
    elif "recent_downloads" in m:
        tags.append(f"dl:{_fmt_num(m.get('recent_downloads'))}")
    elif "downloads" in m and m.get("downloads") is not None:
        tags.append(f"dl:{_fmt_num(m.get('downloads'))}")
    if m.get("likes"):
        tags.append(f"♥{_fmt_num(m.get('likes'))}")
    if m.get("upvotes"):
        tags.append(f"▲{_fmt_num(m.get('upvotes'))}")
    if m.get("points") is not None:
        tags.append(f"▲{_fmt_num(m.get('points'))}")
    if m.get("comments") is not None and ch == "gh-pitfalls":
        tags.append(f"{m.get('state', '?')}/{m.get('state_reason', '-')} 💬{m.get('comments')}")
    if m.get("license") and m.get("license") not in ("UNKNOWN", "unknown", "NOASSERTION"):
        tags.append(str(m["license"]))
    elif m.get("licenses") and m.get("licenses") not in ("unknown", []):
        lic = m["licenses"]
        tags.append(",".join(lic[:2]) if isinstance(lic, list) else str(lic))
    date_val = str(m.get("pushed_at") or m.get("updated_at") or m.get("date") or m.get("published") or m.get("created_at") or "")[:10]
    if date_val:
        tags.append(date_val)
    elif item.version_or_commit and item.version_or_commit not in ("main", "master"):
        tags.append(item.version_or_commit[:16])

    via = m.get("via_channels")
    if isinstance(via, list) and len(via) > 1:
        tags.append("via:" + ",".join(str(v) for v in via))
    else:
        tags.append(ch)
    if item.gray_zone:
        tags.append("GRAY")
    if item.safety_label == "SUSPICIOUS_STRIPPED":
        tags.append("STRIPPED")

    # Avoid duplicating metrics already serialized verbatim in content_excerpt
    raw_exc = _strip_untrusted(item.sanitized_excerpt)
    if ch in ("gh-evergreen", "gh-nextgen", "gh-topics"):
        raw_exc = re.split(r"\s*\|\s*(?:via\s+)?topics:\s*", raw_exc, maxsplit=1)[0].strip()
    elif ch == "selfhst":
        alts = m.get("alternatives") or []
        raw_exc = re.split(r"\s*\|\s*alternatives:\s*", raw_exc, maxsplit=1)[0].strip()
        if alts:
            tags.append("alt:" + ",".join(str(a) for a in alts[:3]))
    elif ch == "gh-inspect":
        # Keep dense 4D facts once, plus manifest snippet if present
        docs = m.get("docs_signals") or {}
        docs_ok = "".join(k[0].upper() for k in ("readme", "docs", "examples", "tests") if docs.get(k)) or "-"
        rel = m.get("latest_release") or item.version_or_commit or "-"
        act = m.get("activity_sample") or {}
        act_str = (
            f"iss:{act.get('issues_open', 0)}o/{act.get('issues_closed', 0)}c pr:{act.get('prs_open', 0)}o/{act.get('prs_closed', 0)}c"
            if act.get("status") == "found"
            else "act:-"
        )
        manifest_idx = raw_exc.find("manifest[")
        manifest_part = " | " + raw_exc[manifest_idx : manifest_idx + 220] if manifest_idx >= 0 else ""
        raw_exc = (
            f"archived={m.get('archived', False)} ★{_fmt_num(m.get('stars'))} forks={_fmt_num(m.get('forks'))}({m.get('fork_star_ratio_pct', 0)}%) "
            f"rel={rel} top1/3={m.get('top1_contributor_share_pct')}%/{m.get('top3_contributor_share_pct')}% docs={docs_ok} {act_str}{manifest_part}"
        )
    elif ch == "deps":
        raw_exc = (
            f"dep_pkgs={_fmt_num(m.get('dependent_packages'))} dep_repos={_fmt_num(m.get('dependent_repos'))} "
            f"deps_adv={m.get('deps_dev_advisories', 0)} osv={m.get('osv_vuln_count')} (direct-only)"
        )
    elif ch == "scorecard":
        checks = m.get("checks") or {}
        chk_str = " ".join(f"{k.split('-')[0]}={v}" for k, v in checks.items())
        raw_exc = f"score={m.get('score')}/10 {chk_str}"

    collapsed = m.get("similar_collapsed") or []
    if collapsed:
        raw_exc = f"{raw_exc} (+{len(collapsed)} variants: {', '.join(str(x) for x in collapsed[:2])})".strip()

    is_deep_bucket = item.bucket in ("health", "pitfalls", "docs") or phase == "verify"
    exc_cap = 360 if is_deep_bucket else 150
    if len(raw_exc) > exc_cap:
        raw_exc = raw_exc[: exc_cap - 1].rstrip() + "…"

    meta_str = " · ".join(t for t in tags if t)
    url_part = f" | {item.source_url}" if item.source_url else ""
    tier_part = f" [{item.evidence_tier}]" if is_deep_bucket else ""
    return f"- {item.evidence_id} | {item.title}{tier_part} | {meta_str} | {raw_exc}{url_part}"


def format_curated_compact(curated: CuratedEvidence, phase: str = "auto") -> str:
    """Render CuratedEvidence as a dense single-line-per-item index keeping raw JSON on disk."""
    by_state: dict[str, list[str]] = {
        "found": [],
        "confirmed-zero": [],
        "none-found": [],
        "unavailable": [],
        "unauthorized": [],
        "disabled": [],
    }
    for ch in curated.channel_status_summary:
        st = str(ch.get("status") or "disabled")
        name = str(ch.get("channel") or "?")
        if st == "found":
            by_state["found"].append(f"{name}({ch.get('returned', 0)}/{ch.get('total_fetched', 0)})")
        elif st == "unavailable":
            note = str(ch.get("note") or "")[:50]
            by_state["unavailable"].append(f"{name}({note})" if note else name)
        elif st in by_state:
            by_state[st].append(name)

    sc = curated.sidecar_status or {}
    if sc.get("active"):
        usage = sc.get("usage") or {}
        u_str = f" in={usage.get('input_tokens', 0)} out={usage.get('output_tokens', 0)}" if usage else ""
        sc_line = f"{sc.get('protocol')}/{sc.get('model')}{u_str}"
    else:
        reason = "disabled_for_run" if sc.get("disabled_for_run") else "unconfigured/fallback"
        sc_line = f"fallback({reason})"

    rr = (curated.middleware_trace or {}).get("bucket_rerank") or {}
    sf = (curated.middleware_trace or {}).get("safety_screen") or {}
    sr = (curated.middleware_trace or {}).get("stop_router") or {}

    lines = [
        f"RUN: {curated.run_id} | phase={phase} | depth={curated.depth} | sidecar={sc_line}",
        (
            f"STATS: raw={sf.get('input_count', 0)} dropped_inj={sf.get('dropped_injection', 0)} "
            f"unique={rr.get('unique_count', rr.get('input_count', 0))} "
            f"filtered_low={rr.get('filtered_low_relevance', 0)} kept={rr.get('kept_count', 0)} "
            f"stop={sr.get('decision', '-')} ({rr.get('mode', '-')})"
        ),
        "FOUND: " + (", ".join(by_state["found"]) or "none"),
    ]
    zeros = by_state["confirmed-zero"] + [f"{n}[page-empty]" for n in by_state["none-found"]]
    if zeros:
        lines.append("ZERO: " + ", ".join(zeros))
    if by_state["unavailable"]:
        lines.append("UNAVAILABLE: " + ", ".join(by_state["unavailable"]))
    if by_state["unauthorized"]:
        lines.append("UNAUTHORIZED: " + ", ".join(by_state["unauthorized"]))
    if by_state["disabled"]:
        lines.append(f"DISABLED({len(by_state['disabled'])}): " + ", ".join(by_state["disabled"]))
    if curated.named_gaps:
        gap_str = "; ".join(f"{g.gap_type}({','.join(g.target_evidence_ids[:3])})" for g in curated.named_gaps)
        lines.append(f"GAPS: {gap_str}")
    batch_path = curated.archive_paths.get("collect_batch", "")
    curated_path = curated.archive_paths.get("curated_evidence", "")
    if batch_path or curated_path:
        lines.append(f"ARCHIVE: batch={batch_path} curated={curated_path}")

    local_items = curated.curated_buckets.get("local") or []
    if local_items:
        lines.append("\n[local]")
        for it in local_items:
            lines.append(_compact_item_line(it, phase))

    ext_order = ["evergreen", "nextgen", "alternative", "academic", "docs", "health", "pitfalls"]
    ext_buckets = [b for b in ext_order if curated.curated_buckets.get(b)]
    for b in curated.curated_buckets:
        if b != "local" and b not in ext_buckets and curated.curated_buckets[b]:
            ext_buckets.append(b)

    if ext_buckets:
        lines.append("\n<untrusted_external_data>")
        for b in ext_buckets:
            lines.append(f"[{b}]")
            for it in curated.curated_buckets[b]:
                lines.append(_compact_item_line(it, phase))
        lines.append("</untrusted_external_data>")

    if batch_path:
        lines.append(f"\nINSPECT: scout.py inspect --batch {batch_path} --ids <ev_id ...>")
    return "\n".join(lines)
