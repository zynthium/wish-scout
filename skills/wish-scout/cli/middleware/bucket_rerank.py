"""[P0] L0/L1 Denoised Bucketed Reranker: canonical entity dedup, BM25+RRF, MMR diversity & quotas."""
from __future__ import annotations

import math
import urllib.parse
from typing import Any

from cli.config import is_loopback_host
from cli.middleware.decision_client import DecisionModelClient
from cli.middleware.safety_screen import neutralize_untrusted_tags
from cli.middleware.text_utils import (
    canonical_entity_key,
    clean_excerpt,
    is_list_or_tutorial_repo,
    tokenize,
    tokenize_set,
)
from cli.schemas import CuratedItem, EvidenceItem, QuerySpec

DEFAULT_BUCKET_QUOTAS = {
    "local": 4,
    "evergreen": 6,
    "nextgen": 6,
    "alternative": 4,
    "docs": 4,
    "health": 8,
    "pitfalls": 6,
    "academic": 4,
}

D1_DISCOVER_BUCKET_QUOTAS = {
    "local": 3,
    "evergreen": 4,
    "nextgen": 4,
    "alternative": 3,
    "docs": 2,
    "health": 2,
    "pitfalls": 2,
    "academic": 3,
}

DISCOVER_BUCKET_QUOTAS = {
    "local": 4,
    "evergreen": 8,
    "nextgen": 8,
    "alternative": 6,
    "docs": 4,
    "health": 4,
    "pitfalls": 4,
    "academic": 6,
}

VERIFY_BUCKET_QUOTAS = {
    "local": 2,
    "evergreen": 4,
    "nextgen": 4,
    "alternative": 2,
    "docs": 6,
    "health": 12,
    "pitfalls": 8,
    "academic": 2,
}

_DISCOVERY_BUCKETS = {"evergreen", "nextgen", "alternative", "academic"}
_TIER_PRIORITY = {
    "runtime_test": 5,
    "source_code": 4,
    "official_doc": 3,
    "community_report": 2,
    "source_metadata": 1,
}
_RRF_K = 60.0
_MIN_DISCOVERY_SCORE = 0.08
_MMR_LAMBDA = 0.72


def quotas_for_phase(phase: str, depth: str = "D2") -> dict[str, int]:
    p = (phase or "auto").strip().lower()
    if p == "discover":
        if (depth or "").strip().upper() == "D1":
            return dict(D1_DISCOVER_BUCKET_QUOTAS)
        return dict(DISCOVER_BUCKET_QUOTAS)
    if p == "verify":
        return dict(VERIFY_BUCKET_QUOTAS)
    return dict(DEFAULT_BUCKET_QUOTAS)


def _strip_untrusted_wrapper(text: str) -> str:
    if not text:
        return ""
    cleaned = text
    if cleaned.startswith("<untrusted_external_data>"):
        cleaned = cleaned[len("<untrusted_external_data>") :]
    if cleaned.endswith("</untrusted_external_data>"):
        cleaned = cleaned[: -len("</untrusted_external_data>")]
    return cleaned


def _rewrap_external(text: str, wrapped: bool) -> str:
    if not wrapped:
        return text
    return f"<untrusted_external_data>{neutralize_untrusted_tags(text)}</untrusted_external_data>"


def _rep_quality(item: EvidenceItem) -> tuple[int, int, int, int]:
    is_hf_paper = 1 if item.channel == "hf-papers" else 0
    tier = _TIER_PRIORITY.get(item.evidence_tier, 1)
    pop = int(item.metrics.get("stars") or item.metrics.get("upvotes") or item.metrics.get("downloads") or item.metrics.get("weekly_downloads") or 0)
    return (is_hf_paper, tier, pop, len(item.content_excerpt or ""))


def _deduplicate_screened(
    screened: list[tuple[EvidenceItem, str, str, bool, bool]],
    query: str,
    excerpt_limit: int,
) -> list[dict[str, Any]]:
    """Collapse cross-channel duplicate discovery entities while recording via_channels and RRF ranks."""
    channel_rank_counter: dict[str, int] = {}
    groups: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    for item, safety_label, excerpt, gray_zone, wrapped in screened:
        rank = channel_rank_counter.get(item.channel, 0) + 1
        channel_rank_counter[item.channel] = rank

        raw_clean = _strip_untrusted_wrapper(excerpt)
        denoised = clean_excerpt(item.channel, raw_clean, query=query, max_chars=excerpt_limit)
        key = canonical_entity_key(item)

        if key not in groups:
            groups[key] = {
                "item": item,
                "safety_label": safety_label,
                "clean_excerpt": denoised,
                "gray_zone": gray_zone,
                "wrapped": wrapped,
                "via_channels": [item.channel],
                "ranks": [rank],
                "collapsed_titles": [],
                "extra_metrics": dict(item.metrics or {}),
            }
            order.append(key)
        else:
            rec = groups[key]
            if item.channel not in rec["via_channels"]:
                rec["via_channels"].append(item.channel)
            rec["ranks"].append(rank)
            rec["gray_zone"] = rec["gray_zone"] or gray_zone
            if safety_label == "SUSPICIOUS_STRIPPED":
                rec["safety_label"] = safety_label
            if _rep_quality(item) > _rep_quality(rec["item"]):
                old_title = rec["item"].title
                if old_title and old_title != item.title and old_title not in rec["collapsed_titles"]:
                    rec["collapsed_titles"].append(old_title)
                merged_metrics = dict(rec["extra_metrics"])
                merged_metrics.update(item.metrics or {})
                rec["item"] = item
                rec["clean_excerpt"] = denoised
                rec["wrapped"] = wrapped
                rec["extra_metrics"] = merged_metrics
            else:
                if item.title and item.title != rec["item"].title and item.title not in rec["collapsed_titles"]:
                    rec["collapsed_titles"].append(item.title)
                for mk, mv in (item.metrics or {}).items():
                    if mk not in rec["extra_metrics"] or rec["extra_metrics"][mk] in ("", None, "UNKNOWN"):
                        rec["extra_metrics"][mk] = mv

    records: list[dict[str, Any]] = []
    for key in order:
        rec = groups[key]
        metrics = dict(rec["extra_metrics"])
        if len(rec["via_channels"]) > 1:
            metrics["via_channels"] = rec["via_channels"]
            metrics["corroboration_count"] = len(rec["via_channels"])
        if rec["collapsed_titles"]:
            metrics["similar_collapsed"] = rec["collapsed_titles"][:4]
        rec["metrics"] = metrics
        records.append(rec)
    return records


def _compute_bm25_rrf_scores(spec: QuerySpec, records: list[dict[str, Any]]) -> dict[str, float]:
    """Zero-dependency Okapi BM25 combined with RRF corroboration and hard-constraint coverage."""
    if not records:
        return {}
    q_terms = [t for t in tokenize(f"{spec.goal} {spec.query} {' '.join(spec.hard_constraints)}")]
    c_terms = tokenize_set(" ".join(spec.hard_constraints), drop_stopwords=True)

    docs_tf: list[dict[str, int]] = []
    doc_lens: list[int] = []
    df: dict[str, int] = {}
    rrf_raw: list[float] = []

    for rec in records:
        item: EvidenceItem = rec["item"]
        doc_text = f"{item.title} {rec['clean_excerpt']} {' '.join(str(v) for v in rec['metrics'].values())}"
        toks = tokenize(doc_text)
        tf: dict[str, int] = {}
        for tok in toks:
            tf[tok] = tf.get(tok, 0) + 1
        docs_tf.append(tf)
        doc_lens.append(len(toks))
        for tok in tf:
            df[tok] = df.get(tok, 0) + 1
        rrf_raw.append(sum(1.0 / (_RRF_K + r) for r in rec["ranks"]))

    n_docs = len(records)
    avgdl = sum(doc_lens) / max(n_docs, 1)
    k1, b = 1.2, 0.75
    bm25_raw: list[float] = []
    q_unique = list(dict.fromkeys(q_terms))
    for tf, dl in zip(docs_tf, doc_lens):
        if not q_unique or dl == 0:
            bm25_raw.append(0.0)
            continue
        total = 0.0
        for qt in q_unique:
            f = tf.get(qt, 0)
            if f == 0:
                continue
            n_q = df.get(qt, 0)
            idf = math.log((n_docs - n_q + 0.5) / (n_q + 0.5) + 1.0)
            denom = f + k1 * (1.0 - b + b * (dl / max(avgdl, 1.0)))
            total += idf * (f * (k1 + 1.0)) / max(denom, 1e-6)
        bm25_raw.append(total)

    max_bm25 = max(bm25_raw) or 1.0
    max_rrf = max(rrf_raw) or 1.0
    scores: dict[str, float] = {}
    for rec, b_val, r_val, tf in zip(records, bm25_raw, rrf_raw, docs_tf):
        item = rec["item"]
        b_norm = b_val / max_bm25 if b_val > 0 else 0.0
        r_norm = r_val / max_rrf
        corrob_bonus = 0.12 * max(0, len(rec["via_channels"]) - 1)
        c_bonus = 0.20 * (len(c_terms & set(tf.keys())) / max(len(c_terms), 1)) if c_terms else 0.0
        if b_val == 0 and c_bonus == 0 and len(rec["via_channels"]) == 1:
            combined = 0.05 * r_norm
        else:
            combined = 0.62 * b_norm + 0.23 * r_norm + c_bonus + corrob_bonus
        if spec.intent == "code_lib" and is_list_or_tutorial_repo(item):
            combined *= 0.45
        scores[item.evidence_id] = round(max(0.0, min(1.0, combined)), 4)
    return scores


def _mmr_select(entries: list[CuratedItem], quota: int, lam: float = _MMR_LAMBDA) -> list[CuratedItem]:
    if len(entries) <= quota:
        return entries
    tok_cache = {
        e.evidence_id: tokenize_set(f"{e.title} {_strip_untrusted_wrapper(e.sanitized_excerpt)[:260]}", drop_stopwords=True)
        for e in entries
    }
    owner_cache = {
        e.evidence_id: (e.title.split("/", 1)[0].lower() if "/" in e.title else "")
        for e in entries
    }
    selected: list[CuratedItem] = [entries[0]]
    remaining = list(entries[1:])
    while remaining and len(selected) < quota:
        best_idx = 0
        best_mmr = -1e9
        for idx, cand in enumerate(remaining):
            c_toks = tok_cache[cand.evidence_id]
            c_owner = owner_cache[cand.evidence_id]
            max_sim = 0.0
            for prev in selected:
                p_toks = tok_cache[prev.evidence_id]
                union = len(c_toks | p_toks)
                jac = (len(c_toks & p_toks) / union) if union else 0.0
                if c_owner and c_owner == owner_cache[prev.evidence_id]:
                    jac = min(1.0, jac + 0.15)
                if jac > max_sim:
                    max_sim = jac
            mmr = lam * cand.rerank_score - (1.0 - lam) * max_sim
            if mmr > best_mmr:
                best_mmr = mmr
                best_idx = idx
        selected.append(remaining.pop(best_idx))
    return selected


def rerank_by_buckets(
    spec: QuerySpec,
    screened: list[tuple[EvidenceItem, str, str, bool, bool]],
    client: DecisionModelClient,
    quotas: dict[str, int] | None = None,
    excerpt_limit: int = 1200,
    min_discovery_score: float = _MIN_DISCOVERY_SCORE,
) -> tuple[dict[str, list[CuratedItem]], dict[str, Any]]:
    bucket_quotas = quotas or quotas_for_phase(spec.phase, spec.depth)
    records = _deduplicate_screened(screened, query=spec.query, excerpt_limit=excerpt_limit)
    lex_by_id = _compute_bm25_rrf_scores(spec, records)
    phase_norm = (spec.phase or "auto").strip().lower()
    sidecar_exc_cap = 500 if phase_norm == "discover" else excerpt_limit

    sidecar_host = urllib.parse.urlsplit(client.config.api_base).hostname or ""
    allow_private = is_loopback_host(sidecar_host)

    grouped_candidates: dict[str, list[tuple[float, dict[str, Any]]]] = {}
    for rec in records:
        item: EvidenceItem = rec["item"]
        if item.channel == "private_kb" and not allow_private:
            continue
        grouped_candidates.setdefault(item.bucket, []).append((lex_by_id.get(item.evidence_id, 0.1), rec))

    sidecar_candidates: list[dict[str, Any]] = []
    for bucket, cands in grouped_candidates.items():
        cap = max(bucket_quotas.get(bucket, 4) * 2, 8)
        if bucket == "pitfalls":
            cands.sort(key=lambda t: (1 if t[1]["item"].channel == "gh-pitfalls" else 0, t[0]), reverse=True)
        else:
            cands.sort(key=lambda t: t[0], reverse=True)
        for _lex, rec in cands[:cap]:
            item = rec["item"]
            sidecar_candidates.append(
                {
                    "id": item.evidence_id,
                    "bucket": item.bucket,
                    "title": item.title,
                    "excerpt": rec["clean_excerpt"][:sidecar_exc_cap],
                }
            )

    model_scores: dict[str, float] = {}
    used_model = False
    if sidecar_candidates and client.enabled:
        batch_payload = {
            "goal": spec.goal,
            "hard_constraints": spec.hard_constraints,
            "items": sidecar_candidates,
        }
        resp = client.decide("rerank_batch", batch_payload)
        if isinstance(resp, dict) and isinstance(resp.get("scores"), list):
            used_model = True
            for entry in resp["scores"]:
                if isinstance(entry, dict) and entry.get("id") and "score" in entry:
                    try:
                        model_scores[str(entry["id"])] = round(float(entry["score"]), 4)
                    except (TypeError, ValueError):
                        pass

    buckets: dict[str, list[CuratedItem]] = {}
    for rec in records:
        item = rec["item"]
        score = model_scores.get(item.evidence_id, lex_by_id.get(item.evidence_id, 0.1))
        buckets.setdefault(item.bucket, []).append(
            CuratedItem(
                evidence_id=item.evidence_id,
                bucket=item.bucket,
                title=item.title,
                source_url=item.source_url,
                rerank_score=score,
                safety_label=rec["safety_label"],
                gray_zone=rec["gray_zone"],
                sanitized_excerpt=_rewrap_external(rec["clean_excerpt"], rec["wrapped"]),
                untrusted_wrapped=rec["wrapped"],
                channel=item.channel,
                version_or_commit=item.version_or_commit,
                evidence_tier=item.evidence_tier,
                metrics=rec["metrics"],
            )
        )

    kept_count = 0
    filtered_low = 0
    for bucket, entries in buckets.items():
        quota = bucket_quotas.get(bucket, 4)
        entries.sort(key=lambda x: x.rerank_score, reverse=True)
        if bucket in _DISCOVERY_BUCKETS and len(entries) > 2 and min_discovery_score > 0:
            above = [e for e in entries if e.rerank_score >= min_discovery_score]
            if not above:
                above = entries[:1]
            filtered_low += len(entries) - len(above)
            entries = above

        if bucket == "pitfalls" and len(entries) > quota:
            gh_entries = [e for e in entries if e.channel == "gh-pitfalls"]
            other_entries = [e for e in entries if e.channel != "gh-pitfalls"]
            if gh_entries and other_entries:
                reserved_gh = gh_entries[: min(4, len(gh_entries), quota)]
                used_ids = {e.evidence_id for e in reserved_gh}
                rest = [e for e in entries if e.evidence_id not in used_ids]
                kept = reserved_gh + rest[: max(0, quota - len(reserved_gh))]
                kept.sort(key=lambda x: x.rerank_score, reverse=True)
                buckets[bucket] = kept
            else:
                buckets[bucket] = entries[:quota]
        elif bucket in _DISCOVERY_BUCKETS:
            buckets[bucket] = _mmr_select(entries, quota)
        else:
            buckets[bucket] = entries[:quota]
        kept_count += len(buckets[bucket])

    return buckets, {
        "mode": "decision_model" if used_model else "bm25_rrf_mmr_fallback",
        "input_count": len(screened),
        "unique_count": len(records),
        "dedup_merged": max(0, len(screened) - len(records)),
        "filtered_low_relevance": filtered_low,
        "sidecar_candidate_count": len(sidecar_candidates),
        "kept_count": kept_count,
        "bucket_counts": {k: len(v) for k, v in buckets.items()},
    }


_TRIAGE_ORDER = {"BLOCKER": 0, "WORKAROUND": 1, "STALE_OR_FIXED": 2, "QUESTION": 3}


def triage_pitfalls(
    buckets: dict[str, list[CuratedItem]],
    client: DecisionModelClient,
) -> dict[str, Any]:
    """Classify curated verify-phase pitfall items into severity/freshness buckets via sidecar."""
    entries = buckets.get("pitfalls") or []
    if not entries or not client.enabled:
        return {"mode": "skipped", "input_count": len(entries)}
    payload_items = [
        {
            "id": it.evidence_id,
            "channel": it.channel,
            "title": it.title,
            "state": str((it.metrics or {}).get("state") or ""),
            "excerpt": _strip_untrusted_wrapper(it.sanitized_excerpt)[:500],
        }
        for it in entries
    ]
    resp = client.decide("pitfall_triage", {"items": payload_items})
    raw_results = resp.get("results") if isinstance(resp, dict) else None
    if not isinstance(raw_results, list):
        return {"mode": "fallback_untriaged", "input_count": len(entries)}
    by_id = {
        str(r["id"]): str(r["label"])
        for r in raw_results
        if isinstance(r, dict) and r.get("id") and r.get("label") in _TRIAGE_ORDER
    }
    counts: dict[str, int] = {}
    for it in entries:
        lbl = by_id.get(it.evidence_id)
        if lbl:
            it.metrics["triage"] = lbl
            counts[lbl] = counts.get(lbl, 0) + 1
    entries.sort(key=lambda x: (_TRIAGE_ORDER.get(str((x.metrics or {}).get("triage") or ""), 1), -x.rerank_score))
    return {"mode": "decision_model", "input_count": len(entries), "labeled_count": len(by_id), "counts": counts}
