"""Typed data contracts for wish-scout pipeline."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ChannelStatus(str, Enum):
    FOUND = "found"
    CONFIRMED_ZERO = "confirmed-zero"
    NONE_FOUND = "none-found"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"
    UNAUTHORIZED = "unauthorized"


class DepthLevel(str, Enum):
    D1 = "D1"
    D2 = "D2"
    D3 = "D3"


class SafetyLabel(str, Enum):
    SAFE = "SAFE"
    SUSPICIOUS_STRIPPED = "SUSPICIOUS_STRIPPED"
    INJECTION = "INJECTION"


class StopDecision(str, Enum):
    STOP_SUFFICIENT = "STOP_SUFFICIENT"
    DIG_DEEPER = "DIG_DEEPER"


VALID_VERDICTS = ("ADOPT", "COMPOSE", "ADAPT", "BUILD", "PIVOT-KILL")


class ClaimLabel(str, Enum):
    SUPPORTED = "SUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    UNMENTIONED = "UNMENTIONED"


@dataclass
class QuerySpec:
    goal: str
    query: str
    hard_constraints: list[str] = field(default_factory=list)
    tech_stack: list[str] = field(default_factory=list)
    intent: str = "code_lib"
    depth: str = DepthLevel.D2.value
    selected_groups: list[str] = field(default_factory=list)
    excluded_channels: list[str] = field(default_factory=list)
    signals: list[str] = field(default_factory=list)
    phase: str = "auto"  # auto | discover | verify


@dataclass
class ChannelRunMeta:
    channel: str
    group: str
    status: str
    total_fetched: int = 0
    returned_count: int = 0
    raw_archive_path: str = ""
    raw_sha256: str = ""
    note: str = ""


@dataclass
class EvidenceItem:
    evidence_id: str
    bucket: str  # local | evergreen | nextgen | alternative | health | pitfalls | academic
    channel: str
    title: str
    source_url: str
    version_or_commit: str = ""
    evidence_tier: str = "source_metadata"  # source_code | runtime_test | official_doc | community_report | source_metadata
    metrics: dict[str, Any] = field(default_factory=dict)
    content_excerpt: str = ""


@dataclass
class CollectBatch:
    run_id: str
    query_spec: QuerySpec
    channels: list[ChannelRunMeta] = field(default_factory=list)
    items: list[EvidenceItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CollectBatch:
        qs = data["query_spec"]
        return cls(
            run_id=data["run_id"],
            query_spec=QuerySpec(
                goal=qs["goal"],
                query=qs["query"],
                hard_constraints=list(qs.get("hard_constraints") or []),
                tech_stack=list(qs.get("tech_stack") or []),
                intent=qs.get("intent", "code_lib"),
                depth=qs.get("depth", DepthLevel.D2.value),
                selected_groups=list(qs.get("selected_groups") or []),
                excluded_channels=list(qs.get("excluded_channels") or []),
                signals=list(qs.get("signals") or []),
                phase=str(qs.get("phase") or "auto"),
            ),
            channels=[
                ChannelRunMeta(
                    channel=c["channel"],
                    group=c.get("group", "G1"),
                    status=c["status"],
                    total_fetched=int(c.get("total_fetched") or 0),
                    returned_count=int(c.get("returned_count") or 0),
                    raw_archive_path=c.get("raw_archive_path", ""),
                    raw_sha256=c.get("raw_sha256", ""),
                    note=c.get("note", ""),
                )
                for c in (data.get("channels") or [])
            ],
            items=[
                EvidenceItem(
                    evidence_id=i["evidence_id"],
                    bucket=i["bucket"],
                    channel=i["channel"],
                    title=i["title"],
                    source_url=i.get("source_url", ""),
                    version_or_commit=i.get("version_or_commit", ""),
                    evidence_tier=i.get("evidence_tier", "source_metadata"),
                    metrics=dict(i.get("metrics") or {}),
                    content_excerpt=i.get("content_excerpt", ""),
                )
                for i in (data.get("items") or [])
            ],
        )


@dataclass
class CuratedItem:
    evidence_id: str
    bucket: str
    title: str
    source_url: str
    rerank_score: float
    safety_label: str
    gray_zone: bool = False
    sanitized_excerpt: str = ""
    untrusted_wrapped: bool = False
    channel: str = ""
    version_or_commit: str = ""
    evidence_tier: str = "source_metadata"
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass
class NamedGap:
    gap_type: str  # pitfalls | supply_chain | source_code | docs
    target_evidence_ids: list[str]
    reason: str


@dataclass
class CuratedEvidence:
    run_id: str
    depth: str
    middleware_trace: dict[str, Any]
    channel_status_summary: list[dict[str, Any]]
    named_gaps: list[NamedGap]
    curated_buckets: dict[str, list[CuratedItem]]
    archive_paths: dict[str, str] = field(default_factory=dict)
    sidecar_status: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ClaimItem:
    claim_id: str
    text: str
    evidence_id: str
    evidence_tier: str = "official_doc"
    locator: str = ""


@dataclass
class DecisionCardDraft:
    run_id: str
    verdict: str
    recommended_target: str
    hard_constraint_matrix: list[dict[str, Any]]
    claims: list[ClaimItem]
    cost_and_exit: dict[str, str]
    cheapest_falsification_test: str
    single_next_step: str

    @classmethod
    def from_dict(cls, data: Any) -> DecisionCardDraft:
        if not isinstance(data, dict):
            raise ValueError("draft.json root must be a JSON object")
        for req_key in ("run_id", "verdict", "recommended_target"):
            if req_key not in data or data[req_key] is None:
                raise ValueError(f"Missing required draft.json field: '{req_key}'")
        for non_empty_key in ("run_id", "verdict"):
            if not isinstance(data[non_empty_key], str) or not data[non_empty_key].strip():
                raise ValueError(f"Required draft.json field '{non_empty_key}' must be a non-empty string")
        verdict_norm = data["verdict"].strip().upper()
        if verdict_norm not in VALID_VERDICTS:
            raise ValueError(
                f"Invalid draft.json verdict '{data['verdict']}'. Expected one of: {', '.join(VALID_VERDICTS)}"
            )
        if not isinstance(data["recommended_target"], str):
            raise ValueError("Required draft.json field 'recommended_target' must be a string")

        raw_claims = data.get("claims")
        if raw_claims is not None and not isinstance(raw_claims, list):
            raise ValueError("draft.json field 'claims' must be an array")
        parsed_claims: list[ClaimItem] = []
        for idx, c in enumerate(raw_claims or []):
            if not isinstance(c, dict):
                raise ValueError(f"draft.json claims[{idx}] must be a JSON object")
            for ck in ("claim_id", "text", "evidence_id"):
                if ck not in c or c[ck] is None or (isinstance(c[ck], str) and not c[ck].strip()):
                    raise ValueError(f"Missing required claim field '{ck}' in claims[{idx}]")
            parsed_claims.append(
                ClaimItem(
                    claim_id=str(c["claim_id"]),
                    text=str(c["text"]),
                    evidence_id=str(c["evidence_id"]),
                    evidence_tier=str(c.get("evidence_tier") or "official_doc"),
                    locator=str(c.get("locator") or ""),
                )
            )

        return cls(
            run_id=data["run_id"],
            verdict=verdict_norm,
            recommended_target=data["recommended_target"],
            hard_constraint_matrix=list(data.get("hard_constraint_matrix") or []),
            claims=parsed_claims,
            cost_and_exit=dict(data.get("cost_and_exit") or {}),
            cheapest_falsification_test=str(data.get("cheapest_falsification_test") or ""),
            single_next_step=str(data.get("single_next_step") or ""),
        )


@dataclass
class ClaimVerification:
    claim_id: str
    label: str
    confidence: float
    gray_zone: bool
    evidence_tier_actual: str = ""
    note: str = ""


@dataclass
class VerifiedDecisionCard:
    run_id: str
    depth: str
    gate_status: str  # READY_FOR_HUMAN | NEEDS_REVISION
    verifier_mode: str
    verifications: list[ClaimVerification]
    blocked_claims: list[str]
    downgraded_to_unverified: list[str]
    sidecar_status: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
