"""[P1] Depth-Aware Decision Card Claim-vs-Raw-Evidence Verifier."""
from __future__ import annotations

import json
import re
from typing import Any

from cli.middleware.decision_client import DecisionModelClient
from cli.middleware.text_utils import tokenize_set as _shared_tokenize_set
from cli.schemas import (
    ClaimLabel,
    ClaimVerification,
    CollectBatch,
    DecisionCardDraft,
    DepthLevel,
    VerifiedDecisionCard,
)

NEGATION_HINTS = (
    "not supported",
    "unsupported",
    "deprecated",
    "does not support",
    "is not supported",
    "不支持",
    "已废弃",
    "存在严重内存泄漏",
)
SOURCE_TIERS = {"source_code", "runtime_test"}

STOP_AND_NEG_TOKENS = {
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "the",
    "and",
    "or",
    "for",
    "with",
    "not",
    "no",
    "does",
    "do",
    "did",
    "can",
    "cannot",
    "support",
    "supported",
    "supports",
    "unsupported",
    "deprecated",
    "mode",
    "run",
    "runs",
    "in",
    "on",
    "to",
    "of",
    "an",
    "that",
    "this",
    "without",
    "支持",
    "不支持",
    "已废弃",
}


_VERIFY_SKIP_METRICS = {"via_channels", "corroboration_count", "similar_collapsed", "safety_label", "gray_zone", "triage"}


def _compact_metrics_for_verify(metrics: dict[str, Any] | None, max_chars: int = 360) -> str:
    if not metrics:
        return ""
    compact: dict[str, Any] = {}
    for k, v in metrics.items():
        if k in _VERIFY_SKIP_METRICS or v in (None, "", [], {}):
            continue
        if isinstance(v, list):
            compact[k] = [str(x)[:40] for x in v[:5]]
        elif isinstance(v, str):
            compact[k] = v[:80]
        else:
            compact[k] = v
    if not compact:
        return ""
    raw = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    return raw[:max_chars]


def _tokenize(text: str) -> set[str]:
    return _shared_tokenize_set(text, drop_stopwords=False)


def _content_tokens(text: str) -> set[str]:
    return _tokenize(text) - STOP_AND_NEG_TOKENS


def _clause_contradicts_claim(claim_text: str, evidence_text: str) -> bool:
    lower_cl = claim_text.lower()
    if any(h in lower_cl for h in NEGATION_HINTS):
        return False

    c_content = _content_tokens(claim_text)
    if not c_content:
        return False

    clauses = [c.strip() for c in re.split(r"[.!?\n;。！？；]+", evidence_text) if c.strip()]
    for clause in clauses:
        lower_clause = clause.lower()
        if not any(h in lower_clause for h in NEGATION_HINTS):
            continue
        clause_content = _content_tokens(clause)
        if not clause_content:
            continue
        shared = c_content & clause_content
        if len(shared) >= 2 or (len(shared) / max(len(c_content), 1)) >= 0.25:
            return True
    return False


def verify_decision_card(
    batch: CollectBatch,
    draft: DecisionCardDraft,
    client: DecisionModelClient,
    depth: str | None = None,
    gray_low: float = 0.45,
    gray_high: float = 0.75,
) -> VerifiedDecisionCard:
    active_depth = depth or batch.query_spec.depth or DepthLevel.D2.value
    strict_source_tier = active_depth == DepthLevel.D3.value
    evidence_map = {item.evidence_id: item for item in batch.items}

    verifications: list[ClaimVerification] = []
    blocked: list[str] = []
    downgraded: list[str] = []
    used_model = False

    # Optional batched sidecar verification for claims with valid evidence_id
    model_results: dict[str, dict[str, Any]] = {}
    batch_claims = []
    for claim in draft.claims:
        ev = evidence_map.get(claim.evidence_id)
        if ev is not None:
            m_str = _compact_metrics_for_verify(ev.metrics, max_chars=360)
            ev_text = f"{ev.title} {ev.version_or_commit} {m_str} {(ev.content_excerpt or '')[:2000]}".strip()
            batch_claims.append({"claim_id": claim.claim_id, "claim": claim.text, "evidence": ev_text})

    if batch_claims and client.enabled:
        resp = client.decide("claim_verify_batch", {"depth": active_depth, "claims": batch_claims})
        if isinstance(resp, dict) and isinstance(resp.get("verifications"), list):
            used_model = True
            for entry in resp["verifications"]:
                if isinstance(entry, dict) and entry.get("claim_id"):
                    model_results[str(entry["claim_id"])] = entry

    for claim in draft.claims:
        ev = evidence_map.get(claim.evidence_id)
        if not ev:
            verifications.append(
                ClaimVerification(
                    claim.claim_id,
                    ClaimLabel.UNMENTIONED.value,
                    0.95,
                    False,
                    "",
                    f"Missing evidence_id: {claim.evidence_id}",
                )
            )
            blocked.append(claim.claim_id)
            continue

        m_str_fb = _compact_metrics_for_verify(ev.metrics, max_chars=600)
        evidence_text = f"{ev.title} {ev.version_or_commit} {m_str_fb} {ev.content_excerpt}".strip()
        m_entry = model_results.get(claim.claim_id)

        if m_entry and m_entry.get("label") in (
            ClaimLabel.SUPPORTED.value,
            ClaimLabel.CONTRADICTED.value,
            ClaimLabel.UNMENTIONED.value,
        ):
            label = str(m_entry["label"])
            conf = float(m_entry.get("confidence", 0.85))
            gray = gray_low <= conf <= gray_high
            note = str(m_entry.get("note", ""))
        else:
            c_tokens = _tokenize(claim.text)
            e_tokens = _tokenize(evidence_text)
            overlap = len(c_tokens & e_tokens) / max(len(c_tokens), 1)
            if _clause_contradicts_claim(claim.text, evidence_text):
                label, conf, gray, note = (
                    ClaimLabel.CONTRADICTED.value,
                    0.82,
                    False,
                    "Clause-level negation signal contradicts claim content",
                )
            elif overlap >= 0.35:
                label, conf, gray, note = (
                    ClaimLabel.SUPPORTED.value,
                    round(min(0.92, 0.55 + overlap * 0.4), 2),
                    False,
                    "",
                )
            elif overlap >= 0.18:
                label, conf, gray, note = (
                    ClaimLabel.UNMENTIONED.value,
                    0.58,
                    True,
                    "Weak lexical coverage; placed in gray zone for human spot check",
                )
            else:
                label, conf, gray, note = (
                    ClaimLabel.UNMENTIONED.value,
                    0.85,
                    False,
                    "Insufficient supporting evidence in archived excerpt",
                )

        # Depth-specific evidence tier enforcement
        prefix = f"{note.strip()} " if note.strip() else ""
        if active_depth == DepthLevel.D1.value and label == ClaimLabel.SUPPORTED.value:
            note = prefix + "[D1 shallow pass: README/metadata only, not verified via pitfalls or source]"
        elif strict_source_tier and label == ClaimLabel.SUPPORTED.value and ev.evidence_tier not in SOURCE_TIERS:
            gray = True
            note = prefix + (
                f"[D3 strict mode requires source_code/runtime_test, got {ev.evidence_tier}; downgraded for review]"
            )

        verifications.append(ClaimVerification(claim.claim_id, label, conf, gray, ev.evidence_tier, note))
        if label == ClaimLabel.CONTRADICTED.value:
            blocked.append(claim.claim_id)
        elif label == ClaimLabel.UNMENTIONED.value or gray:
            downgraded.append(claim.claim_id)

    if not draft.claims and active_depth in (DepthLevel.D2.value, DepthLevel.D3.value):
        verifications.append(
            ClaimVerification(
                "c_missing_claims",
                ClaimLabel.UNMENTIONED.value,
                0.95,
                False,
                "",
                f"{active_depth} decision card draft must include at least one claim backed by evidence_id",
            )
        )
        blocked.append("c_missing_claims")

    # Cross-check hard_constraint_matrix evidence references (and D3 strict tier for PASS entries)
    for idx, row in enumerate(draft.hard_constraint_matrix or [], start=1):
        if not isinstance(row, dict):
            continue
        hc_id = f"hc_{idx}"
        ev_id = str(row.get("evidence_id") or "").strip().strip("[]")
        status_val = str(row.get("status") or "").strip().upper()
        missing_ref = not ev_id or ev_id.lower() in ("n/a", "none", "-", "unverified")
        if missing_ref:
            if status_val in ("PASS", "FAIL", "PARTIAL"):
                verifications.append(
                    ClaimVerification(
                        hc_id,
                        ClaimLabel.UNMENTIONED.value,
                        0.95,
                        False,
                        "",
                        f"hard_constraint_matrix[{idx - 1}] marked {status_val} without a valid evidence_id",
                    )
                )
                blocked.append(hc_id)
            continue
        ev = evidence_map.get(ev_id)
        if ev is None:
            verifications.append(
                ClaimVerification(
                    hc_id,
                    ClaimLabel.UNMENTIONED.value,
                    0.95,
                    False,
                    "",
                    f"Missing evidence_id referenced by hard_constraint_matrix[{idx - 1}]: {ev_id}",
                )
            )
            blocked.append(hc_id)
        elif strict_source_tier and status_val == "PASS" and ev.evidence_tier not in SOURCE_TIERS:
            verifications.append(
                ClaimVerification(
                    hc_id,
                    ClaimLabel.SUPPORTED.value,
                    0.65,
                    True,
                    ev.evidence_tier,
                    f"[D3 strict mode: hard_constraint_matrix[{idx - 1}] marked PASS using {ev.evidence_tier}; requires source_code/runtime_test]",
                )
            )
            downgraded.append(hc_id)

    gate_status = "NEEDS_REVISION" if blocked else "READY_FOR_HUMAN"
    return VerifiedDecisionCard(
        run_id=draft.run_id,
        depth=active_depth,
        gate_status=gate_status,
        verifier_mode="decision_model" if used_model else "lexical_fallback",
        verifications=verifications,
        blocked_claims=blocked,
        downgraded_to_unverified=downgraded,
        sidecar_status=client.status_summary(),
    )
