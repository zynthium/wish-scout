"""[P0] Bucketed Reranker: Preserves quotas across local/evergreen/nextgen/alternative/pitfalls/academic."""
from __future__ import annotations

import re
from typing import Any

from cli.middleware.decision_client import DecisionModelClient
from cli.schemas import CuratedItem, EvidenceItem, QuerySpec

DEFAULT_BUCKET_QUOTAS = {
    "local": 4,
    "evergreen": 4,
    "nextgen": 4,
    "alternative": 3,
    "pitfalls": 4,
    "academic": 3,
}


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
    if screened and client.enabled:
        batch_payload = {
            "goal": spec.goal,
            "hard_constraints": spec.hard_constraints,
            "items": [
                {"id": item.evidence_id, "bucket": item.bucket, "title": item.title, "excerpt": excerpt}
                for item, _, excerpt, _, _ in screened
            ],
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
            score = _lexical_score(spec, item, excerpt)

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
        entries.sort(key=lambda x: x.rerank_score, reverse=True)
        buckets[bucket] = entries[: bucket_quotas.get(bucket, 4)]
        kept_count += len(buckets[bucket])

    return buckets, {
        "mode": "decision_model" if used_model else "lexical_bucket_fallback",
        "input_count": len(screened),
        "kept_count": kept_count,
        "bucket_counts": {k: len(v) for k, v in buckets.items()},
    }
