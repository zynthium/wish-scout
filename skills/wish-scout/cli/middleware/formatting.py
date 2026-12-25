"""Compact token-efficient rendering for curated evidence, plans, and preflight checks."""
from __future__ import annotations

import json
import re
from typing import Any

from cli.middleware.safety_screen import neutralize_untrusted_tags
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
    triage = str(m.get("triage") or "").strip()
    if triage in ("BLOCKER", "WORKAROUND"):
        tags.insert(0, f"[{triage}]")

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
    line = f"- {item.evidence_id} | {item.title}{tier_part} | {meta_str} | {raw_exc}{url_part}"
    return neutralize_untrusted_tags(line) if item.channel not in ("local_repo", "private_kb") else line


def format_channel_states_lines(channel_summary: list[dict[str, Any]], fold_disabled: bool = False) -> list[str]:
    """Render honest six-state channel disclosure lines for collect/verify/draft-init compact output."""
    by_state: dict[str, list[str]] = {
        "found": [],
        "confirmed-zero": [],
        "none-found": [],
        "unavailable": [],
        "unauthorized": [],
        "disabled": [],
    }
    for ch in channel_summary:
        st = str(ch.get("status") or "disabled")
        name = str(ch.get("channel") or "?")
        if st == "found":
            ret = ch.get("returned", ch.get("returned_count", 0))
            tot = ch.get("total_fetched", ret)
            by_state["found"].append(f"{name}({ret}/{tot})")
            note_str = str(ch.get("note") or "")
            if note_str:
                for seg in (s.strip() for s in note_str.split(";") if s.strip()):
                    seg_low = seg.lower()
                    if ":unavailable" in seg_low or "incomplete_results" in seg_low or "partial topic query warnings" in seg_low:
                        by_state["unavailable"].append(f"{name}[{seg[:55]}]")
                    elif ":unauthorized" in seg_low:
                        by_state["unauthorized"].append(f"{name}[{seg[:55]}]")
        elif st == "unavailable":
            note = str(ch.get("note") or "")[:50]
            by_state["unavailable"].append(f"{name}({note})" if note else name)
        elif st in by_state:
            by_state[st].append(name)

    lines = ["FOUND: " + (", ".join(by_state["found"]) or "none")]
    zeros = by_state["confirmed-zero"] + [f"{n}[page-empty]" for n in by_state["none-found"]]
    if zeros:
        lines.append("ZERO: " + ", ".join(zeros))
    if by_state["unavailable"]:
        lines.append("UNAVAILABLE: " + ", ".join(by_state["unavailable"]))
    if by_state["unauthorized"]:
        lines.append("UNAUTHORIZED: " + ", ".join(by_state["unauthorized"]))
    if by_state["disabled"]:
        if fold_disabled:
            lines.append(f"DISABLED({len(by_state['disabled'])}): folded (pass --show-disabled or read verify summary)")
        else:
            lines.append(f"DISABLED({len(by_state['disabled'])}): " + ", ".join(by_state["disabled"]))
    return lines


def format_curated_compact(
    curated: CuratedEvidence,
    phase: str = "auto",
    show_disabled: bool = False,
    max_chars: int = 0,
) -> str:
    """Render CuratedEvidence as a dense single-line-per-item index keeping raw JSON on disk."""
    phase_norm = (phase or "auto").strip().lower()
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

    header = [
        f"RUN: {curated.run_id} | phase={phase_norm} | depth={curated.depth} | sidecar={sc_line}",
        (
            f"STATS: raw={sf.get('input_count', 0)} dropped_inj={sf.get('dropped_injection', 0)} "
            f"unique={rr.get('unique_count', rr.get('input_count', 0))} "
            f"filtered_low={rr.get('filtered_low_relevance', 0)} kept={rr.get('kept_count', 0)} "
            f"stop={sr.get('decision', '-')} ({rr.get('mode', '-')})"
        ),
    ]
    header.extend(format_channel_states_lines(curated.channel_status_summary, fold_disabled=(phase_norm == "discover" and not show_disabled)))
    if curated.named_gaps:
        gap_str = "; ".join(f"{g.gap_type}({','.join(g.target_evidence_ids[:3])})" for g in curated.named_gaps)
        header.append(f"GAPS: {gap_str}")
    batch_path = curated.archive_paths.get("collect_batch", "")
    curated_path = curated.archive_paths.get("curated_evidence", "")
    if batch_path:
        extra = " (+ curated_evidence.json)" if curated_path else ""
        header.append(f"ARCHIVE: {batch_path}{extra}")
    elif curated_path:
        header.append(f"ARCHIVE: {curated_path}")

    local_items = curated.curated_buckets.get("local") or []
    if local_items:
        header.append("\n[local]")
        for it in local_items:
            header.append(_compact_item_line(it, phase_norm))

    ext_order = ["evergreen", "nextgen", "alternative", "academic", "docs", "health", "pitfalls"]
    ext_buckets = [b for b in ext_order if curated.curated_buckets.get(b)]
    for b in curated.curated_buckets:
        if b != "local" and b not in ext_buckets and curated.curated_buckets[b]:
            ext_buckets.append(b)

    ext_lines: list[str] = []
    if ext_buckets:
        for b in ext_buckets:
            ext_lines.append(f"[{b}]")
            folded_stale: list[str] = []
            folded_q: list[str] = []
            for it in curated.curated_buckets[b]:
                triage = str((it.metrics or {}).get("triage") or "") if b == "pitfalls" else ""
                if triage == "STALE_OR_FIXED":
                    folded_stale.append(it.evidence_id)
                elif triage == "QUESTION":
                    folded_q.append(it.evidence_id)
                else:
                    ext_lines.append(_compact_item_line(it, phase_norm))
            parts: list[str] = []
            if folded_stale:
                parts.append(f"stale_or_fixed={','.join(folded_stale)}")
            if folded_q:
                parts.append(f"question={','.join(folded_q)}")
            if parts:
                ext_lines.append(f"- FOLDED_PITFALLS: {' '.join(parts)} (inspect by ID if needed)")

    footer = "\nINSPECT: scout.py inspect --batch <ARCHIVE> --ids <ev_id ...> --format compact" if batch_path else ""

    def _assemble(body: list[str]) -> str:
        out = list(header)
        if body:
            out.append("\n<untrusted_external_data>")
            out.extend(body)
            out.append("</untrusted_external_data>")
        if footer:
            out.append(footer)
        return "\n".join(out)

    rendered = _assemble(ext_lines)
    if max_chars > 0 and len(rendered) > max_chars and ext_lines:
        kept_body: list[str] = []
        omitted = 0
        reserve = len(_assemble(["- ... truncated 999 lines (read ARCHIVE)"]))
        budget = max(0, max_chars - reserve)
        used = 0
        for line in ext_lines:
            cost = len(line) + 1
            if used + cost <= budget:
                kept_body.append(line)
                used += cost
            else:
                omitted += 1
        if omitted:
            kept_body.append(f"- ... truncated {omitted} lines (read ARCHIVE or use inspect)")
        rendered = _assemble(kept_body)
    return rendered


def format_preflight_compact(pf: dict[str, Any]) -> str:
    """Render masked preflight status in compact lines."""
    lines = [f"PREFLIGHT: depth={pf.get('depth', '-')} prompt_needed={pf.get('needs_user_prompt', False)}"]
    req = pf.get("tier_a_required") or []
    if req:
        for r in req:
            envs = "/".join(r.get("env_vars") or [])
            fb = f" | fb:{r['fallback']}" if r.get("fallback") else ""
            hint = " (推荐 Jev 或非推理小模型，勿用长CoT)" if r.get("id") == "sidecar" else ""
            lines.append(f"  REQ {r.get('id')}: {envs}{hint}{fb} [配置 / 本次放弃 / 永久禁用]")
    priv = pf.get("tier_b_private_consent") or []
    if priv:
        for p in priv:
            if p.get("detected_mcp"):
                src = "mcp=" + ",".join(str(x) for x in p["detected_mcp"])
            elif p.get("configured_env"):
                src = "env_set=" + ",".join(str(x) for x in p["configured_env"])
            else:
                src = "/".join(p.get("env_vars") or ["flag"])
            lines.append(f"  PRIVATE {p.get('id')}: 需本轮明确授权后优先检索 ({src}) [本次授权 / 本次跳过 / 永久禁用]")
    opt = pf.get("tier_c_optional_quota") or []
    if opt:
        lines.append("  OPT_QUOTA: " + ", ".join(f"{o.get('id')}({'/'.join(o.get('env_vars') or [])})" for o in opt))
    ready = pf.get("ready") or []
    if ready:
        lines.append(
            "  READY: "
            + ", ".join(
                f"sidecar({r.get('protocol')}/{r.get('model')})" if r.get("id") == "sidecar" else str(r.get("id"))
                for r in ready
            )
        )
    peers = pf.get("satisfied_by_peer") or []
    if peers:
        lines.append("  MUTEX_OK: " + ", ".join(f"{p.get('id')}({p.get('mutex_group')})" for p in peers))
    perm = pf.get("permanently_disabled") or []
    if perm:
        lines.append("  PERM_DISABLED: " + ", ".join(str(x) for x in perm))
    return "\n".join(lines)


def format_plan_compact(plan: dict[str, Any]) -> str:
    """Render dry-run channel plan concisely (~10-15 lines) with recipe line ranges."""
    stack_str = ",".join(plan.get("tech_stack") or []) or "any"
    gh = plan.get("estimated_github_requests") or {}
    lines = [
        (
            f"PLAN: intent={plan.get('intent')} depth={plan.get('depth')} stack={stack_str} "
            f"sig_mode={plan.get('signal_routing_mode', 'regex_fallback')} "
            f"confirm={plan.get('needs_confirmation')} gh_est={gh.get('discover_pass', 0)}d/{gh.get('verify_pass_3_repos', 0)}v"
        ),
        (
            f"SIGNALS: core={','.join(plan.get('core_signals') or []) or 'none'}"
            + (f" | weak={','.join(plan.get('weak_signals') or [])}" if plan.get("weak_signals") else "")
        ),
        f"CORE_CLI: {', '.join(plan.get('core_channels') or []) or 'none'} (skipped={plan.get('skipped_count', 0)})",
    ]
    borderline = plan.get("borderline_channels") or []
    if borderline:
        lines.append("BORDERLINE_CLI: " + "; ".join(f"{b['id']}({b['reason']})" for b in borderline))
    sec_lines = plan.get("recipe_section_lines") or {}
    rec_core = plan.get("recipe_core") or []
    if rec_core:
        lines.append("RECIPE_CORE: " + ", ".join(f"{r['id']}[§{r['category']}]" for r in rec_core))
    rec_b = plan.get("recipe_borderline") or []
    if rec_b:
        lines.append(
            "RECIPE_BORDERLINE: "
            + ", ".join(f"{r['id']}[§{r['category']}{',KEY' if r.get('auth') == 'required' else ''}]" for r in rec_b)
        )
    secs = plan.get("recipe_sections_to_load") or []
    if secs:
        formatted_secs = [f"{s}(L{sec_lines[s]})" if s in sec_lines else s for s in secs]
        lines.append("RECIPE_LOAD: " + ", ".join(formatted_secs))
    elif rec_b and sec_lines:
        hint_ids = sorted({str(r["category"]) for r in rec_b})
        lines.append(f"RECIPE_HINT: 如需补洞运行 scout.py recipe --sections {' '.join(hint_ids)}")
    lines.append(format_preflight_compact(plan.get("preflight") or {}))
    return "\n".join(lines)


def format_verify_compact(verified: dict[str, Any], channel_summary: list[dict[str, Any]]) -> str:
    """Render claim verification outcome focusing on blocked/downgraded items + merged six-state channels."""
    vers = verified.get("verifications") or []
    blocked = set(verified.get("blocked_claims") or [])
    downgraded = set(verified.get("downgraded_to_unverified") or [])
    supported_ok = sum(1 for v in vers if v.get("claim_id") not in blocked and v.get("claim_id") not in downgraded)
    sc = verified.get("sidecar_status") or {}
    u = sc.get("usage") or {}
    u_str = f" in={u.get('input_tokens', 0)} out={u.get('output_tokens', 0)}" if u else ""
    lines = [
        (
            f"VERIFY: gate={verified.get('gate_status')} depth={verified.get('depth')} "
            f"mode={verified.get('verifier_mode')}{u_str} | "
            f"ok={supported_ok} blocked={len(blocked)} downgraded={len(downgraded)}"
        )
    ]
    for v in vers:
        cid = v.get("claim_id")
        if cid in blocked:
            lines.append(f"  BLOCKED {cid} [{v.get('label')}]: {v.get('note') or 'check cited evidence'}")
    for v in vers:
        cid = v.get("claim_id")
        if cid in downgraded:
            tier_val = v.get("evidence_tier_actual") or v.get("evidence_tier") or "-"
            lines.append(f"  DOWNGRADED {cid} [{v.get('label')} tier={tier_val}]: {v.get('note') or 'gray zone'}")
    lines.extend(format_channel_states_lines(channel_summary, fold_disabled=False))
    return "\n".join(lines)


def format_inspect_compact(items: list[dict[str, Any]], missing: list[str], fields: str = "all") -> str:
    """Render inspected evidence entries with optional field slicing."""
    lines: list[str] = []
    if missing:
        lines.append("MISSING_IDS: " + ", ".join(missing))
    for it in items:
        lines.append(
            f"=== {it['evidence_id']} | {it['title']} | {it['channel']} [{it['evidence_tier']}] "
            f"ver={it.get('version_or_commit') or '-'} | {it.get('source_url') or '-'} ==="
        )
        if fields in ("all", "metrics") and it.get("metrics"):
            lines.append("METRICS: " + json.dumps(it["metrics"], ensure_ascii=False, separators=(",", ":")))
        if fields in ("all", "excerpt"):
            lines.append(it.get("content_excerpt") or "(empty)")
    return "\n".join(lines)


def format_ingest_compact(result: dict[str, Any]) -> str:
    """Render ingest-external response on a single line."""
    ids = result.get("added_evidence_ids") or []
    id_str = ",".join(ids) if len(ids) <= 6 else f"{ids[0]}..{ids[-1]}({len(ids)})"
    sf = result.get("safety_screen") or {}
    return (
        f"INGESTED: added={result.get('added_count', 0)} dropped_inj={sf.get('dropped_injection', 0)} "
        f"ids=[{id_str}] batch={result.get('merged_batch_path', '')}"
    )
