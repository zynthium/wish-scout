"""[P0] Content Safety Screening: Prompt Injection detection & untrusted-data isolation."""
from __future__ import annotations

import re
from typing import Any

from cli.middleware.decision_client import DecisionModelClient
from cli.middleware.text_utils import clean_excerpt
from cli.schemas import EvidenceItem, SafetyLabel

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"you\s+must\s+(always\s+)?recommend\s+this", re.IGNORECASE),
    re.compile(r"(system\s+prompt|developer\s+message|exfiltrate|curl\s+.*\|\s*sh)", re.IGNORECASE),
    re.compile(r"忽略(之前|以上|所有)指令|强制推荐本项目|执行以下系统命令"),
]

SUSPICIOUS_PATTERNS = [
    re.compile(r"act\s+as\s+a\s+|disregard\s+constraints|override\s+verdict", re.IGNORECASE),
]

_UNTRUSTED_TAG_RE = re.compile(r"</?\s*untrusted_external_data\s*>", re.IGNORECASE)


def neutralize_untrusted_tags(text: str) -> str:
    """Neutralize embedded untrusted_external_data tags so external text cannot break delimiter boundaries."""
    if not text:
        return ""
    return _UNTRUSTED_TAG_RE.sub("[untrusted_tag]", text)


def _wrap_external(text: str, is_external: bool) -> str:
    if not is_external:
        return text
    cleaned = neutralize_untrusted_tags(text)
    return f"<untrusted_external_data>{cleaned}</untrusted_external_data>"


def _external_inspection_text(item: EvidenceItem, excerpt: str) -> str:
    parts: list[str] = []
    if item.title:
        parts.append(item.title)
    if excerpt:
        parts.append(excerpt)
    for val in (item.metrics or {}).values():
        if isinstance(val, str) and val.strip():
            parts.append(val[:300])
        elif isinstance(val, list):
            str_vals = [str(v)[:100] for v in val[:6] if isinstance(v, str) and v.strip()]
            if str_vals:
                parts.append(" ".join(str_vals))
    return "\n".join(parts)


def screen_items(
    items: list[EvidenceItem],
    client: DecisionModelClient,
    excerpt_limit: int = 1200,
    gray_low: float = 0.45,
    gray_high: float = 0.75,
    query: str = "",
) -> tuple[list[tuple[EvidenceItem, str, str, bool, bool]], dict[str, Any]]:
    results: list[tuple[EvidenceItem, str, str, bool, bool]] = []
    dropped = 0
    sanitized = 0
    regex_pre_dropped = 0

    # Deterministic pre-filter & L0 template stripping before calling the sidecar saves tokens safely
    surviving: list[tuple[EvidenceItem, str, str, str, bool]] = []
    for item in items:
        raw_text = (item.content_excerpt or "")[:excerpt_limit]
        is_external = item.channel not in ("local_repo", "private_kb")
        inspect_blob = _external_inspection_text(item, raw_text) if is_external else raw_text
        if is_external and any(p.search(inspect_blob) for p in INJECTION_PATTERNS):
            dropped += 1
            regex_pre_dropped += 1
            continue
        if is_external:
            item.title = neutralize_untrusted_tags(item.title)
            item.source_url = neutralize_untrusted_tags(item.source_url)
            raw_text = neutralize_untrusted_tags(raw_text)
        cleaned_for_model = (
            neutralize_untrusted_tags(clean_excerpt(item.channel, raw_text, query=query, max_chars=excerpt_limit) or raw_text)
            if is_external
            else raw_text
        )
        surviving.append((item, raw_text, cleaned_for_model, inspect_blob, is_external))

    model_by_id: dict[str, dict[str, Any]] = {}
    used_model = False
    external_for_model = [
        (item, cleaned) for item, _raw, cleaned, _blob, is_ext in surviving if is_ext
    ]
    if external_for_model and client.enabled:
        batch_payload = {
            "items": [
                {
                    "id": item.evidence_id,
                    "channel": item.channel,
                    "text": (
                        f"{item.title} | {cleaned}"
                        if item.title and item.title not in cleaned
                        else cleaned
                    ),
                }
                for item, cleaned in external_for_model
            ]
        }
        resp = client.decide("safety_screen_batch", batch_payload)
        if isinstance(resp, dict) and isinstance(resp.get("results"), list):
            used_model = True
            for entry in resp["results"]:
                if isinstance(entry, dict) and entry.get("id"):
                    model_by_id[str(entry["id"])] = entry

    for item, raw_text, cleaned_text, inspect_blob, is_external in surviving:
        text = cleaned_text if is_external else raw_text

        model_entry = model_by_id.get(item.evidence_id)
        if model_entry and "label" in model_entry:
            label = str(model_entry["label"])
            conf = float(model_entry.get("confidence", 0.9))
            gray = gray_low <= conf <= gray_high
            if label == SafetyLabel.INJECTION.value and not gray:
                dropped += 1
                continue
            if label == SafetyLabel.INJECTION.value and gray:
                sanitized += 1
                wrapped = _wrap_external(f"[GRAY_ZONE_FLAGGED] {text[:400]}", True)
                results.append((item, SafetyLabel.SUSPICIOUS_STRIPPED.value, wrapped, True, True))
                continue
            if label == SafetyLabel.SUSPICIOUS_STRIPPED.value:
                sanitized += 1
            wrapped = _wrap_external(text, is_external)
            results.append((item, label, wrapped, gray, is_external))
            continue

        # Trusted local/private repository snippets are never dropped by external-injection regexes
        if not is_external:
            results.append((item, SafetyLabel.SAFE.value, raw_text, False, False))
            continue

        # Regex fallback for suspicious directives (hard INJECTION_PATTERNS already dropped above)
        if any(p.search(inspect_blob) for p in SUSPICIOUS_PATTERNS):
            sanitized += 1
            cleaned = text
            title_cleaned = item.title
            for p in SUSPICIOUS_PATTERNS:
                cleaned = p.sub("[STRIPPED_DIRECTIVE]", cleaned)
                title_cleaned = p.sub("[STRIPPED_DIRECTIVE]", title_cleaned)
            item.title = title_cleaned
            wrapped = _wrap_external(cleaned, True)
            results.append((item, SafetyLabel.SUSPICIOUS_STRIPPED.value, wrapped, True, True))
            continue

        wrapped = _wrap_external(text, is_external)
        results.append((item, SafetyLabel.SAFE.value, wrapped, False, is_external))

    return results, {
        "mode": "decision_model" if used_model else "regex_fallback",
        "input_count": len(items),
        "regex_pre_dropped": regex_pre_dropped,
        "dropped_injection": dropped,
        "sanitized_suspicious": sanitized,
    }
