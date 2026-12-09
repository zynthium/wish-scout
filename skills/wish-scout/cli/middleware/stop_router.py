"""[P1] Depth-Aware Early-Stopping & Named-Gap Router."""
from __future__ import annotations

from typing import Any

from cli.middleware.decision_client import DecisionModelClient
from cli.schemas import CuratedItem, DepthLevel, NamedGap, QuerySpec, StopDecision


def decide_stop_or_dig(
    spec: QuerySpec,
    curated_buckets: dict[str, list[CuratedItem]],
    client: DecisionModelClient,
) -> tuple[list[NamedGap], dict[str, Any]]:
    # Depth D1 always short-circuits after shallow README/meta pass
    if spec.depth == DepthLevel.D1.value:
        return [], {
            "mode": "depth_policy_D1",
            "decision": StopDecision.STOP_SUFFICIENT.value,
            "confidence": 1.0,
            "note": "short_circuited_by_depth_D1",
        }

    # In explicit D2/D3 discover phase, G4 verify channels are intentionally deferred; skip redundant sidecar RTT
    if (spec.phase or "auto").strip().lower() == "discover" and spec.depth in (DepthLevel.D2.value, DepthLevel.D3.value):
        local_hits = curated_buckets.get("local", [])
        if local_hits and local_hits[0].evidence_tier == "source_code" and local_hits[0].rerank_score >= 0.80:
            return [], {
                "mode": "phase_policy_discover_shortcircuit",
                "decision": StopDecision.STOP_SUFFICIENT.value,
                "confidence": 0.85,
                "note": "Strong local source-code match found in discover phase; eligible for early exit.",
            }
        top_ids = [
            i.evidence_id
            for b in ("evergreen", "nextgen", "alternative")
            for i in curated_buckets.get(b, [])[:2]
        ]
        gaps = (
            [NamedGap("pitfalls", top_ids[:3], "G4 verify channels deferred in discover phase; proceed to targeted --phase verify")]
            if top_ids
            else []
        )
        return gaps, {
            "mode": "phase_policy_discover_shortcircuit",
            "decision": StopDecision.DIG_DEEPER.value if gaps else StopDecision.STOP_SUFFICIENT.value,
            "confidence": 0.9,
            "note": "skipped sidecar stop_router in explicit discover phase",
        }

    if client.enabled:
        payload = {
            "goal": spec.goal,
            "depth": spec.depth,
            "hard_constraints": spec.hard_constraints,
            "bucket_summary": {
                b: [
                    {
                        "id": i.evidence_id,
                        "title": i.title,
                        "score": i.rerank_score,
                        "channel": i.channel,
                        "evidence_tier": i.evidence_tier,
                    }
                    for i in items
                ]
                for b, items in curated_buckets.items()
            },
        }
        model_resp = client.decide("stop_router", payload)
        if isinstance(model_resp, dict) and model_resp.get("decision") in (
            StopDecision.STOP_SUFFICIENT.value,
            StopDecision.DIG_DEEPER.value,
        ):
            gaps: list[NamedGap] = []
            for g in model_resp.get("named_gaps") or []:
                if isinstance(g, dict) and g.get("gap_type"):
                    gaps.append(
                        NamedGap(
                            gap_type=str(g["gap_type"]),
                            target_evidence_ids=[str(x) for x in (g.get("target_evidence_ids") or [])],
                            reason=str(g.get("reason") or ""),
                        )
                    )
            return gaps, {
                "mode": "decision_model",
                "decision": model_resp["decision"],
                "confidence": float(model_resp.get("confidence", 0.8)),
            }

    local_hits = curated_buckets.get("local", [])
    if local_hits and local_hits[0].evidence_tier == "source_code" and local_hits[0].rerank_score >= 0.80:
        return [], {
            "mode": "rule_early_stop_fallback",
            "decision": StopDecision.STOP_SUFFICIENT.value,
            "confidence": 0.85,
            "note": "Strong local source-code match found; eligible for early exit.",
        }

    top_items = [
        i
        for b in ("evergreen", "nextgen", "alternative")
        for i in curated_buckets.get(b, [])[:2]
    ]
    top_candidates = [i.evidence_id for i in top_items]
    has_gh_candidates = any("github.com/" in (i.source_url or "").lower() for i in top_items)
    pitfall_items = curated_buckets.get("pitfalls", [])
    has_targeted_pitfalls = any(i.channel == "gh-pitfalls" for i in pitfall_items)

    gaps = []
    if top_candidates and (not pitfall_items or (has_gh_candidates and not has_targeted_pitfalls)):
        reason = (
            "Only generic community comments found; shortlisted GitHub repos lack targeted gh-pitfalls evidence"
            if pitfall_items
            else "Shortlisted candidates lack Issue/community pitfall evidence"
        )
        gaps.append(NamedGap("pitfalls", top_candidates[:3], reason))
    elif top_candidates and not curated_buckets.get("health"):
        gaps.append(NamedGap("supply_chain", top_candidates[:3], "Shortlisted candidates lack 4D health/deps/Scorecard evidence"))
    if spec.depth == DepthLevel.D3.value and top_candidates:
        has_source = any(
            i.evidence_tier in ("source_code", "runtime_test")
            for b in ("evergreen", "nextgen", "alternative", "health")
            for i in curated_buckets.get(b, [])
        )
        if not has_source:
            gaps.append(NamedGap("source_code", top_candidates[:2], "D3 mode requires source_code/manifest evidence for shortlisted candidates"))

    decision = StopDecision.DIG_DEEPER.value if gaps else StopDecision.STOP_SUFFICIENT.value
    return gaps, {
        "mode": "rule_early_stop_fallback",
        "decision": decision,
        "confidence": 0.78,
    }
