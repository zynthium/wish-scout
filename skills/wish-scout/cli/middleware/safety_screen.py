"""[P0] Content Safety Screening: Prompt Injection detection & untrusted-data isolation."""
from __future__ import annotations

import re
from typing import Any

from cli.middleware.decision_client import DecisionModelClient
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


def _wrap_external(text: str, is_external: bool) -> str:
    if not is_external:
        return text
    if text.startswith("<untrusted_external_data>"):
        return text
    return f"<untrusted_external_data>{text}</untrusted_external_data>"


def screen_items(
    items: list[EvidenceItem],
    client: DecisionModelClient,
    excerpt_limit: int = 1200,
    gray_low: float = 0.45,
    gray_high: float = 0.75,
) -> tuple[list[tuple[EvidenceItem, str, str, bool, bool]], dict[str, Any]]:
    results: list[tuple[EvidenceItem, str, str, bool, bool]] = []
    dropped = 0
    sanitized = 0

    model_by_id: dict[str, dict[str, Any]] = {}
    used_model = False
    external_items = [item for item in items if item.channel not in ("local_repo", "private_kb")]
    if external_items and client.enabled:
        batch_payload = {
            "items": [
                {"id": item.evidence_id, "channel": item.channel, "text": (item.content_excerpt or "")[:excerpt_limit]}
                for item in external_items
            ]
        }
        resp = client.decide("safety_screen_batch", batch_payload)
        if isinstance(resp, dict) and isinstance(resp.get("results"), list):
            used_model = True
            for entry in resp["results"]:
                if isinstance(entry, dict) and entry.get("id"):
                    model_by_id[str(entry["id"])] = entry

    for item in items:
        text = (item.content_excerpt or "")[:excerpt_limit]
        is_external = item.channel not in ("local_repo", "private_kb")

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
            results.append((item, SafetyLabel.SAFE.value, text, False, False))
            continue

        # Regex fallback (also covers any external item missing from batch sidecar response)
        if any(p.search(text) for p in INJECTION_PATTERNS):
            dropped += 1
            continue

        if any(p.search(text) for p in SUSPICIOUS_PATTERNS):
            sanitized += 1
            cleaned = text
            for p in SUSPICIOUS_PATTERNS:
                cleaned = p.sub("[STRIPPED_DIRECTIVE]", cleaned)
            wrapped = _wrap_external(cleaned, True)
            results.append((item, SafetyLabel.SUSPICIOUS_STRIPPED.value, wrapped, True, True))
            continue

        wrapped = _wrap_external(text, is_external)
        results.append((item, SafetyLabel.SAFE.value, wrapped, False, is_external))

    return results, {
        "mode": "decision_model" if used_model else "regex_fallback",
        "input_count": len(items),
        "dropped_injection": dropped,
        "sanitized_suspicious": sanitized,
    }
