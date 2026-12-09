"""[P0] Bucketed Reranker: Preserves quotas across local/evergreen/nextgen/alternative/pitfalls/academic."""
from __future__ import annotations

import re
import urllib.parse
from typing import Any

from cli.config import is_loopback_host
from cli.middleware.decision_client import DecisionModelClient
from cli.schemas import CuratedItem, EvidenceItem, QuerySpec

DEFAULT_BUCKET_QUOTAS = {
    "local": 4,
    "evergreen": 4,
    "nextgen": 4,
    "alternative": 3,
    "health": 8,
    "pitfalls": 6,
    "academic": 3,
}


def _strip_untrusted_wrapper(text: str) -> str:
    if not text:
        return ""
    cleaned = text
    if cleaned.startswith("<untrusted_external_data>"):
        cleaned = cleaned[len("<untrusted_external_data>") :]
    if cleaned.endswith("</untrusted_external_data>"):
        cleaned = cleaned[: -len("</untrusted_external_data>")]
    return cleaned


def _tokenize(text: str) -> set[str]:
    return {t.lower() for t in re.findall(r"[A-Za-z0-9_+-]{2,}|[\u4e00-\u9fff]{2,}", text)}


def _lexical_score(spec: QuerySpec, item: EvidenceItem, text: str) -> float:
    query_tokens = _tokenize(f"{spec.goal} {spec.query} {' '.join(spec.hard_constraints)}")
    doc_tokens = _tokenize(f"{item.title} {text} {' '.join(str(v) for v in item.metrics.values())}")
    if not query_tokens or not doc_tokens:
        return 0.1
    overlap = len(query_tokens & doc_tokens) / max(len(query_tokens), 1)
    constraint_tokens = _tokenize(" ".join(spec.hard_constraints))
    c_bonus = 0.25 * (len(constraint_tokens & doc_tokens) / max(len(constraint_tokens), 1)) if constraint_tokens else 0.0
    return round(min(1.0, overlap * 0.85 + c_bonus), 4)


def rerank_by_buckets(
    spec: QuerySpec,
    screened: list[tuple[EvidenceItem, str, str, bool, bool]],
    client: DecisionModelClient,
    quotas: dict[str, int] | None = None,
) -> tuple[dict[str, list[CuratedItem]], dict[str, Any]]:
    bucket_quotas = quotas or DEFAULT_BUCKET_QUOTAS
    buckets: dict[str, list[CuratedItem]] = {}

    model_scores: dict[str, float] = {}
    used_model = False
    lex_by_id: dict[str, float] = {}
    grouped_candidates: dict[str, list[tuple[float, EvidenceItem, str]]] = {}

    sidecar_host = urllib.parse.urlsplit(client.config.api_base).hostname or ""
    allow_private = is_loopback_host(sidecar_host)

    for item, _safety_label, excerpt, _gray_zone, _wrapped in screened:
        clean_excerpt = _strip_untrusted_wrapper(excerpt)
        lex = _lexical_score(spec, item, clean_excerpt)
        lex_by_id[item.evidence_id] = lex
        if item.channel == "private_kb" and not allow_private:
            continue
        grouped_candidates.setdefault(item.bucket, []).append((lex, item, clean_excerpt))

    sidecar_candidates: list[dict[str, Any]] = []
    for bucket, cands in grouped_candidates.items():
        cap = max(bucket_quotas.get(bucket, 4) * 2, 8)
        if bucket == "pitfalls":
            cands.sort(key=lambda t: (1 if t[1].channel == "gh-pitfalls" else 0, t[0]), reverse=True)
        else:
            cands.sort(key=lambda t: t[0], reverse=True)
        for _lex, item, clean_excerpt in cands[:cap]:
            sidecar_candidates.append(
                {
                    "id": item.evidence_id,
                    "bucket": item.bucket,
                    "title": item.title,
                    "excerpt": clean_excerpt,
                }
            )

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

    for item, safety_label, excerpt, gray_zone, wrapped in screened:
        if item.evidence_id in model_scores:
            score = model_scores[item.evidence_id]
        else:
            score = lex_by_id.get(item.evidence_id, _lexical_score(spec, item, _strip_untrusted_wrapper(excerpt)))

        buckets.setdefault(item.bucket, []).append(
            CuratedItem(
                evidence_id=item.evidence_id,
                bucket=item.bucket,
                title=item.title,
                source_url=item.source_url,
                rerank_score=score,
                safety_label=safety_label,
                gray_zone=gray_zone,
                sanitized_excerpt=excerpt,
                untrusted_wrapped=wrapped,
                channel=item.channel,
                version_or_commit=item.version_or_commit,
                evidence_tier=item.evidence_tier,
                metrics=item.metrics,
            )
        )

    kept_count = 0
    for bucket, entries in buckets.items():
        quota = bucket_quotas.get(bucket, 4)
        entries.sort(key=lambda x: x.rerank_score, reverse=True)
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
        else:
            buckets[bucket] = entries[:quota]
        kept_count += len(buckets[bucket])

    return buckets, {
        "mode": "decision_model" if used_model else "lexical_bucket_fallback",
        "input_count": len(screened),
        "sidecar_candidate_count": len(sidecar_candidates),
        "kept_count": kept_count,
        "bucket_counts": {k: len(v) for k, v in buckets.items()},
    }
