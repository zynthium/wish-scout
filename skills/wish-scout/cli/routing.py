"""Channel group (G0-G5) and depth (D1/D2/D3) resolution engine."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from cli.schemas import ChannelRunMeta, ChannelStatus, DepthLevel


@dataclass(frozen=True)
class ChannelDef:
    id: str
    group: str
    privacy: str = "public"  # local | private | public
    deep_only: bool = False
    opt_in: bool = False
    stacks: tuple[str, ...] = ()


CHANNEL_CATALOG: tuple[ChannelDef, ...] = (
    # G0: Local & Private Assets
    ChannelDef("local_repo", "G0", privacy="local"),
    ChannelDef("private_kb", "G0", privacy="private"),
    # G1: Open Source & Package Registries
    ChannelDef("gh-evergreen", "G1"),
    ChannelDef("gh-nextgen", "G1"),
    ChannelDef("gh-topics", "G1"),
    ChannelDef("awesome-list", "G1", opt_in=True),
    ChannelDef("npm", "G1", stacks=("js", "ts", "node", "javascript", "typescript")),
    ChannelDef("crates", "G1", stacks=("rust", "cargo")),
    ChannelDef("ecosystems", "G1"),
    # G2: Product Alternatives & Launch Trends
    ChannelDef("selfhst", "G2"),
    ChannelDef("hn-show", "G2"),
    # G3: AI / Agent Ecosystem
    ChannelDef("mcp-registry", "G3"),
    ChannelDef("hf", "G3"),
    ChannelDef("modelscope", "G3"),
    # G4: Pitfalls & Supply-Chain Health
    ChannelDef("gh-pitfalls", "G4", deep_only=True),
    ChannelDef("hn-pitfalls", "G4", deep_only=True),
    ChannelDef("lobsters", "G4", deep_only=True, opt_in=True),
    ChannelDef("gh-inspect", "G4", deep_only=True),
    ChannelDef("deps", "G4", deep_only=True),
    ChannelDef("scorecard", "G4", deep_only=True),
    ChannelDef("eol", "G4", deep_only=True),
    # G5: Docs & Academic Specs
    ChannelDef("arxiv", "G5"),
    ChannelDef("context7", "G5"),
)

INTENT_DEFAULT_GROUPS: dict[str, list[str]] = {
    "code_lib": ["G0", "G1", "G4"],
    "ai_agent": ["G0", "G1", "G3", "G4"],
    "product_alt": ["G0", "G1", "G2", "G4"],
    "infra": ["G0", "G1", "G2", "G4", "G5"],
}

DEPTH_EXCERPT_LIMITS: dict[str, int] = {
    DepthLevel.D1.value: 600,
    DepthLevel.D2.value: 1200,
    DepthLevel.D3.value: 2000,
}


def resolve_channels(
    intent: str,
    tech_stack: list[str],
    depth: str = DepthLevel.D2.value,
    include_groups: list[str] | None = None,
    exclude_groups: list[str] | None = None,
    include_channels: list[str] | None = None,
    exclude_channels: list[str] | None = None,
    enable_private: bool = False,
) -> tuple[list[ChannelDef], list[ChannelRunMeta]]:
    """Resolve active channels and record disabled/unauthorized channels honestly.

    Precedence:
      exclude_channels > private hard gate > opt_in > D1 deep_only skip
      > include_channels > exclude_groups / include_groups / intent defaults > stack filter.
    """
    stacks = {s.lower() for s in tech_stack if s.strip()}
    base_groups = {
        g.upper() for g in (include_groups or INTENT_DEFAULT_GROUPS.get(intent, ["G0", "G1", "G4"]))
    }
    ex_groups = {g.upper() for g in (exclude_groups or [])}
    in_ch = set(include_channels or [])
    ex_ch = set(exclude_channels or [])

    active: list[ChannelDef] = []
    skipped_meta: list[ChannelRunMeta] = []

    for ch in CHANNEL_CATALOG:
        # 1. Explicit exclusion always wins
        if ch.id in ex_ch:
            skipped_meta.append(
                ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="excluded_by_user")
            )
            continue

        # 2. Private hard gate
        if ch.privacy == "private" and not enable_private:
            if ch.id in in_ch or (ch.group in base_groups and ch.group not in ex_groups):
                skipped_meta.append(
                    ChannelRunMeta(
                        ch.id,
                        ch.group,
                        ChannelStatus.UNAUTHORIZED.value,
                        note="requires_explicit_enable_private",
                    )
                )
            else:
                skipped_meta.append(
                    ChannelRunMeta(
                        ch.id,
                        ch.group,
                        ChannelStatus.DISABLED.value,
                        note="private_disabled_by_default",
                    )
                )
            continue

        # 3. Opt-in channels stay disabled unless explicitly included
        if ch.opt_in and ch.id not in in_ch:
            skipped_meta.append(
                ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="opt_in_channel")
            )
            continue

        # 4. Depth D1 skips deep_only G4 channels unless explicitly force-included
        if depth == DepthLevel.D1.value and ch.deep_only and ch.id not in in_ch:
            skipped_meta.append(
                ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="skipped_by_depth_D1")
            )
            continue

        # 5. Explicit channel inclusion overrides group exclusions (after safety/depth gates)
        if ch.id in in_ch:
            active.append(ch)
            continue

        # 6. Group inclusion
        in_selected_group = (ch.group in base_groups) and (ch.group not in ex_groups)
        if not in_selected_group:
            note = "excluded_group_by_user" if ch.group in ex_groups else "not_selected_by_intent"
            skipped_meta.append(ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note=note))
            continue

        # 7. Language stack filter for language-specific registries
        if ch.stacks and stacks and not (set(ch.stacks) & stacks):
            skipped_meta.append(
                ChannelRunMeta(ch.id, ch.group, ChannelStatus.DISABLED.value, note="filtered_by_tech_stack")
            )
            continue

        active.append(ch)

    return active, skipped_meta


def list_catalog_summary() -> list[dict[str, Any]]:
    return [
        {
            "id": c.id,
            "group": c.group,
            "privacy": c.privacy,
            "deep_only": c.deep_only,
            "opt_in": c.opt_in,
            "stacks": list(c.stacks),
        }
        for c in CHANNEL_CATALOG
    ]
