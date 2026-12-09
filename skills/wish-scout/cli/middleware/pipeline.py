"""Lightweight depth-aware middleware orchestrator."""
from __future__ import annotations

from cli.middleware.bucket_rerank import rerank_by_buckets, triage_pitfalls
from cli.middleware.decision_client import DecisionModelClient
from cli.middleware.safety_screen import screen_items
from cli.middleware.stop_router import decide_stop_or_dig
from cli.routing import DEPTH_EXCERPT_LIMITS
from cli.schemas import CollectBatch, CuratedEvidence, DepthLevel


def run_curation_pipeline(
    batch: CollectBatch,
    client: DecisionModelClient | None = None,
    archive_paths: dict[str, str] | None = None,
) -> CuratedEvidence:
    decision_client = client or DecisionModelClient()
    depth = batch.query_spec.depth or DepthLevel.D2.value
    excerpt_limit = DEPTH_EXCERPT_LIMITS.get(depth, 1200)

    screened, safety_trace = screen_items(
        batch.items, decision_client, excerpt_limit=excerpt_limit, query=batch.query_spec.query
    )
    curated_buckets, rerank_trace = rerank_by_buckets(batch.query_spec, screened, decision_client, excerpt_limit=excerpt_limit)
    triage_trace = (
        triage_pitfalls(curated_buckets, decision_client)
        if (batch.query_spec.phase or "auto").strip().lower() == "verify"
        else {"mode": "skipped", "input_count": len(curated_buckets.get("pitfalls") or [])}
    )
    named_gaps, stop_trace = decide_stop_or_dig(batch.query_spec, curated_buckets, decision_client)

    return CuratedEvidence(
        run_id=batch.run_id,
        depth=depth,
        middleware_trace={
            "safety_screen": safety_trace,
            "bucket_rerank": rerank_trace,
            "pitfall_triage": triage_trace,
            "stop_router": stop_trace,
        },
        channel_status_summary=[
            {
                "channel": c.channel,
                "group": c.group,
                "status": c.status,
                "total_fetched": c.total_fetched,
                "returned": c.returned_count,
                "note": c.note,
            }
            for c in batch.channels
        ],
        named_gaps=named_gaps,
        curated_buckets=curated_buckets,
        archive_paths=dict(archive_paths or {}),
        sidecar_status=decision_client.status_summary(),
    )
