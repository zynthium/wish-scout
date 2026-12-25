#!/usr/bin/env python3
"""wish-scout v1.1 CLI entrypoint (G0-G5 channels, signal/phase routing, preflight, L0/L1 denoising & sidecar)."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Callable
import uuid

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cli.collectors.academic_docs import collect_arxiv, collect_context7
from cli.collectors.ecosystem_ai import (
    collect_clawhub,
    collect_hf,
    collect_hn,
    collect_lobsters,
    collect_mcp_registry,
    collect_modelscope,
    collect_selfhst,
)
from cli.collectors.github import (
    check_rate_limit,
    collect_awesome_diff,
    collect_awesome_list,
    collect_github_inspect,
    collect_github_pitfalls,
    collect_github_repos,
    collect_github_topics,
    has_github_token,
)
from cli.collectors.local_repo import collect_local_repo, collect_private_kb
from cli.collectors.registries import (
    collect_crates,
    collect_deps_and_osv,
    collect_ecosystems,
    collect_eol,
    collect_npm,
    collect_scorecard,
    parse_package_spec,
)
from cli.config import (
    clear_channel_preferences,
    clear_sidecar_config,
    get_sidecar_status,
    load_channel_preferences,
    load_sidecar_config,
    save_channel_preferences,
    save_sidecar_config,
)
from cli.middleware.claim_verifier import verify_decision_card
from cli.middleware.decision_client import DecisionModelClient
from cli.middleware.formatting import (
    format_channel_states_lines,
    format_curated_compact,
    format_ingest_compact,
    format_inspect_compact,
    format_plan_compact,
    format_preflight_compact,
    format_verify_compact,
)
from cli.middleware.pipeline import run_curation_pipeline
from cli.middleware.safety_screen import neutralize_untrusted_tags, screen_items
from cli.middleware.text_utils import clean_excerpt
from cli.routing import (
    DEPTH_EXCERPT_LIMITS,
    VALID_SIGNALS,
    list_catalog_summary,
    list_recipe_catalog_summary,
    plan_channels,
    resolve_channels,
)
from cli.schemas import (
    ChannelRunMeta,
    ChannelStatus,
    CollectBatch,
    DecisionCardDraft,
    EvidenceItem,
    QuerySpec,
)
from cli.storage.raw_archive import archive_json, get_raw_dir

LOBSTERS_TAG_ALIASES: dict[str, str] = {
    "js": "javascript",
    "ts": "javascript",
    "typescript": "javascript",
    "node": "nodejs",
    "golang": "go",
    "py": "python",
    "rs": "rust",
    "cargo": "rust",
}

EOL_PRODUCT_ALIASES: dict[str, str] = {
    "js": "nodejs",
    "ts": "nodejs",
    "node": "nodejs",
    "typescript": "nodejs",
    "javascript": "nodejs",
    "py": "python",
    "pypi": "python",
    "golang": "go",
    "cargo": "rust",
    "rs": "rust",
    "pg": "postgresql",
    "postgres": "postgresql",
    "k8s": "kubernetes",
}

_VALID_TIERS = {"source_code", "runtime_test", "official_doc", "community_report", "source_metadata"}
_VALID_BUCKETS = {"local", "evergreen", "nextgen", "alternative", "docs", "health", "pitfalls", "academic"}


def _resolve_output_format(explicit: str) -> str:
    val = (explicit or "").strip().lower()
    if val in ("json", "compact"):
        return val
    env_val = os.environ.get("SCOUT_DEFAULT_FORMAT", "json").strip().lower()
    return env_val if env_val in ("json", "compact") else "json"


def _has_nonempty_scout_dir(repo_path: str) -> bool:
    """Check strictly inside --repo-path/.scout for existing history entries (never scan outside repo)."""
    try:
        scout_dir = Path(repo_path).expanduser() / ".scout"
        return scout_dir.is_dir() and any(scout_dir.iterdir())
    except OSError:
        return False


def _channel_meta_dicts(channels: list[ChannelRunMeta]) -> list[dict[str, Any]]:
    return [
        {
            "channel": c.channel,
            "group": c.group,
            "status": c.status,
            "total_fetched": c.total_fetched,
            "returned": c.returned_count,
            "note": c.note,
        }
        for c in channels
    ]


def _normalize_lobsters_tag(stack: list[str]) -> str:
    if not stack:
        return "programming"
    raw = stack[0].strip().lower()
    if not raw:
        return "programming"
    return LOBSTERS_TAG_ALIASES.get(raw, raw)


def _normalize_eol_product(package: str, stack: list[str]) -> str:
    raw = package.strip().lower() or (stack[0].strip().lower() if stack else "")
    if not raw:
        return ""
    tok = raw.split()[0]
    return EOL_PRODUCT_ALIASES.get(tok, tok)


def _infer_ecosystem(explicit: str, tech_stack: list[str]) -> str:
    if explicit:
        return explicit.lower()
    lowered = {s.lower() for s in tech_stack}
    if lowered & {"rust", "cargo"}:
        return "cargo"
    if lowered & {"python", "pypi"}:
        return "pypi"
    if lowered & {"go", "golang"}:
        return "go"
    if lowered & {"js", "ts", "node", "javascript", "typescript", "npm"}:
        return "npm"
    return "npm"


def _collect_package_specs(args: argparse.Namespace) -> list[tuple[str, str, str]]:
    raw_list: list[str] = []
    if getattr(args, "packages", None):
        raw_list.extend(str(p).strip() for p in args.packages if str(p).strip())
    if getattr(args, "package", "").strip():
        single = args.package.strip()
        if args.package_version.strip() and "@" not in single[1:]:
            single = f"{single}@{args.package_version.strip()}"
        if args.ecosystem.strip() and ":" not in single:
            single = f"{args.ecosystem.strip()}:{single}"
        raw_list.append(single)
    seen: set[tuple[str, str, str]] = set()
    parsed: list[tuple[str, str, str]] = []
    for raw in raw_list:
        spec = parse_package_spec(raw, default_eco=getattr(args, "ecosystem", ""), default_version=getattr(args, "package_version", ""))
        if spec[1] and spec not in seen:
            seen.add(spec)
            parsed.append(spec)
    return parsed[:5]


def _run_multi_target_channel(
    channel_id: str,
    group: str,
    targets: list[str],
    worker: Callable[[str], tuple[ChannelRunMeta, list[EvidenceItem]]],
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    clean_targets = [t.strip() for t in targets if t.strip()]
    if not clean_targets:
        return ChannelRunMeta(channel_id, group, ChannelStatus.DISABLED.value, note="no targets supplied"), []

    by_idx: dict[int, tuple[ChannelRunMeta, list[EvidenceItem]]] = {}
    if len(clean_targets) == 1:
        by_idx[0] = worker(clean_targets[0])
    else:
        with ThreadPoolExecutor(max_workers=min(5, len(clean_targets))) as pool:
            futs = {pool.submit(worker, tgt): idx for idx, tgt in enumerate(clean_targets)}
            for fut in as_completed(futs):
                idx = futs[fut]
                tgt = clean_targets[idx]
                try:
                    by_idx[idx] = fut.result()
                except Exception as exc:
                    by_idx[idx] = (ChannelRunMeta(channel_id, group, ChannelStatus.UNAVAILABLE.value, note=f"{tgt}: {str(exc)[:140]}"), [])

    all_items: list[EvidenceItem] = []
    metas: list[ChannelRunMeta] = []
    notes: list[str] = []
    for idx, tgt in enumerate(clean_targets):
        meta, items = by_idx[idx]
        metas.append(meta)
        all_items.extend(items)
        notes.append(f"{tgt}:{meta.status}" + (f"({meta.note})" if meta.note else ""))

    if all_items:
        agg_status = ChannelStatus.FOUND.value
    elif all(m.status == ChannelStatus.CONFIRMED_ZERO.value for m in metas):
        agg_status = ChannelStatus.CONFIRMED_ZERO.value
    elif any(m.status == ChannelStatus.UNAUTHORIZED.value for m in metas):
        agg_status = ChannelStatus.UNAUTHORIZED.value
    elif any(m.status == ChannelStatus.UNAVAILABLE.value for m in metas):
        agg_status = ChannelStatus.UNAVAILABLE.value
    elif any(m.status == ChannelStatus.NONE_FOUND.value for m in metas):
        agg_status = ChannelStatus.NONE_FOUND.value
    elif any(m.status == ChannelStatus.CONFIRMED_ZERO.value for m in metas):
        agg_status = ChannelStatus.CONFIRMED_ZERO.value
    else:
        agg_status = ChannelStatus.DISABLED.value

    return (
        ChannelRunMeta(
            channel_id,
            group,
            agg_status,
            total_fetched=sum(m.total_fetched for m in metas),
            returned_count=len(all_items),
            raw_archive_path=next((m.raw_archive_path for m in metas if m.raw_archive_path), ""),
            raw_sha256=next((m.raw_sha256 for m in metas if m.raw_sha256), ""),
            note="; ".join(notes),
        ),
        all_items,
    )


def _build_collector_task(
    ch_id: str,
    run_id: str,
    spec: QuerySpec,
    args: argparse.Namespace,
    excerpt_limit: int,
) -> Callable[[], tuple[ChannelRunMeta, list[EvidenceItem]]] | None:
    if ch_id == "local_repo":
        return lambda: collect_local_repo(
            spec.query,
            repo_path=args.repo_path,
            excerpt_limit=excerpt_limit,
            include_history=bool(args.include_history),
        )
    if ch_id == "private_kb":
        return lambda: collect_private_kb(spec.query, excerpt_limit=excerpt_limit)
    if ch_id == "gh-evergreen":
        return lambda: collect_github_repos(run_id, spec.query, mode="evergreen", excerpt_limit=excerpt_limit)
    if ch_id == "gh-nextgen":
        return lambda: collect_github_repos(run_id, spec.query, mode="nextgen", excerpt_limit=excerpt_limit)
    if ch_id == "gh-topics":
        return lambda: collect_github_topics(
            run_id,
            spec.query,
            seed_repos=args.seed_repos or None,
            topics=args.topics or None,
            excerpt_limit=excerpt_limit,
        )
    if ch_id == "awesome-list":
        if not args.awesome_repos:
            return lambda: (
                ChannelRunMeta("awesome-list", "G1", ChannelStatus.DISABLED.value, note="requires --awesome-repos <owner/repo>"),
                [],
            )
        return lambda: _run_multi_target_channel(
            "awesome-list",
            "G1",
            args.awesome_repos[:3],
            lambda repo: collect_awesome_list(run_id, repo, query=spec.query, excerpt_limit=excerpt_limit),
        )
    if ch_id == "awesome-diff":
        if not args.awesome_repos:
            return lambda: (
                ChannelRunMeta("awesome-diff", "G1", ChannelStatus.DISABLED.value, note="requires --awesome-repos <owner/repo>"),
                [],
            )
        return lambda: _run_multi_target_channel(
            "awesome-diff",
            "G1",
            args.awesome_repos[:3],
            lambda repo: collect_awesome_diff(
                run_id,
                repo,
                months=args.awesome_months,
                target_path=args.awesome_path,
                excerpt_limit=excerpt_limit,
            ),
        )
    if ch_id == "npm":
        return lambda: collect_npm(run_id, spec.query, excerpt_limit=excerpt_limit)
    if ch_id == "crates":
        return lambda: collect_crates(run_id, spec.query, sort=args.crates_sort, excerpt_limit=excerpt_limit)
    if ch_id == "ecosystems":
        pkg_specs = _collect_package_specs(args)
        if not pkg_specs:
            return lambda: (
                ChannelRunMeta("ecosystems", "G1", ChannelStatus.DISABLED.value, note="requires --package(s) for exact lookup"),
                [],
            )
        return lambda: _run_multi_target_channel(
            "ecosystems",
            "G1",
            [f"{e}:{p}" if e else p for e, p, _v in pkg_specs],
            lambda raw: collect_ecosystems(
                run_id,
                parse_package_spec(raw)[1],
                ecosystem=parse_package_spec(raw)[0],
                excerpt_limit=excerpt_limit,
            ),
        )
    if ch_id == "selfhst":
        return lambda: collect_selfhst(run_id, spec.query, excerpt_limit=excerpt_limit)
    if ch_id == "hn-show":
        return lambda: collect_hn(run_id, spec.query, mode="show", sort=args.hn_sort, excerpt_limit=excerpt_limit)
    if ch_id == "hn-pitfalls":
        targets = [t.strip() for t in (args.pitfall_targets or []) if t.strip()]
        if not targets and args.target_repos:
            targets = [r.strip().split("/")[-1] for r in args.target_repos if r.strip()]
        targets = list(dict.fromkeys(targets))[:4]
        if targets:
            return lambda: _run_multi_target_channel(
                "hn-pitfalls",
                "G4",
                targets,
                lambda tgt: collect_hn(run_id, tgt, mode="pitfalls", hits=5, excerpt_limit=excerpt_limit, target_label=tgt),
            )
        return lambda: collect_hn(run_id, spec.query, mode="pitfalls", excerpt_limit=excerpt_limit)
    if ch_id == "lobsters":
        return lambda: collect_lobsters(
            run_id,
            _normalize_lobsters_tag(spec.tech_stack),
            query=spec.query,
            excerpt_limit=excerpt_limit,
        )
    if ch_id == "mcp-registry":
        return lambda: collect_mcp_registry(run_id, spec.query, excerpt_limit=excerpt_limit)
    if ch_id == "clawhub":
        return lambda: collect_clawhub(run_id, spec.query, excerpt_limit=excerpt_limit)
    if ch_id.startswith("hf-"):
        kind = ch_id.split("-", 1)[1]
        return lambda k=kind: collect_hf(run_id, spec.query, kind=k, excerpt_limit=excerpt_limit)
    if ch_id.startswith("modelscope-"):
        kind = ch_id.split("-", 1)[1]
        return lambda k=kind: collect_modelscope(run_id, spec.query, kind=k, excerpt_limit=excerpt_limit)
    if ch_id == "arxiv":
        return lambda: collect_arxiv(run_id, spec.query, excerpt_limit=excerpt_limit)
    if ch_id == "context7":
        c7_lib = (args.context7_lib or "").strip()
        if not c7_lib and spec.phase == "verify":
            return lambda: (
                ChannelRunMeta("context7", "G5", ChannelStatus.DISABLED.value, note="requires --context7-lib for targeted doc lookup"),
                [],
            )
        if c7_lib.startswith("/"):
            return lambda: collect_context7(run_id, spec.query, library_id=c7_lib, excerpt_limit=excerpt_limit)
        return lambda: collect_context7(run_id, spec.query, library_name=c7_lib, excerpt_limit=excerpt_limit)
    if ch_id == "eol":
        raw_products = [p.strip() for p in (args.eol_products or []) if p.strip()]
        if not raw_products:
            pkg_specs = _collect_package_specs(args)
            raw_products = [p for _e, p, _v in pkg_specs]
        products = list(dict.fromkeys(_normalize_eol_product(p, []) for p in raw_products if p.strip()))[:5]
        products = [p for p in products if p]
        if not products:
            return lambda: (
                ChannelRunMeta("eol", "G4", ChannelStatus.DISABLED.value, note="requires --eol-products or --package(s) for targeted EOL check"),
                [],
            )
        return lambda: _run_multi_target_channel("eol", "G4", products, lambda prod: collect_eol(run_id, prod))
    if ch_id == "deps":
        pkg_specs = _collect_package_specs(args)
        if not pkg_specs:
            return lambda: (
                ChannelRunMeta("deps", "G4", ChannelStatus.DISABLED.value, note="requires --package(s) for targeted check"),
                [],
            )

        def _run_dep(raw: str) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
            eco, pkg, ver = parse_package_spec(raw)
            return collect_deps_and_osv(run_id, _infer_ecosystem(eco, spec.tech_stack), pkg, version=ver)

        labels = [f"{e}:{p}@{v}" if (e and v) else (f"{e}:{p}" if e else (f"{p}@{v}" if v else p)) for e, p, v in pkg_specs]
        return lambda: _run_multi_target_channel("deps", "G4", labels, _run_dep)
    if ch_id in ("gh-pitfalls", "gh-inspect", "scorecard"):
        repos = [r.strip() for r in (args.target_repos or []) if r.strip()][:5]
        if not repos:
            return lambda c=ch_id: (
                ChannelRunMeta(c, "G4", ChannelStatus.DISABLED.value, note="requires --target-repos (owner/repo) for verify pass"),
                [],
            )
        if ch_id == "gh-pitfalls":
            return lambda: collect_github_pitfalls(run_id, repos, state=args.pitfall_state, excerpt_limit=excerpt_limit)
        if ch_id == "gh-inspect":
            return lambda: _run_multi_target_channel(
                "gh-inspect",
                "G4",
                repos,
                lambda repo: collect_github_inspect(run_id, repo, depth=spec.depth, excerpt_limit=excerpt_limit),
            )
        return lambda: _run_multi_target_channel(
            "scorecard",
            "G4",
            repos,
            lambda repo: collect_scorecard(run_id, repo),
        )
    return None


def cmd_collect(args: argparse.Namespace) -> int:
    run_id = args.run_id or f"scout_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    include_channels = list(args.include_channels or [])
    exclude_channels = list(args.exclude_channels or [])
    if args.awesome_repos and "awesome-list" not in include_channels and "awesome-diff" not in include_channels and "awesome-list" not in exclude_channels:
        include_channels.append("awesome-list")
    if args.context7_lib.strip() and "context7" not in include_channels and "context7" not in exclude_channels:
        include_channels.append("context7")
    if args.hf_kind:
        hf_ch = f"hf-{args.hf_kind}"
        if hf_ch not in include_channels and hf_ch not in exclude_channels:
            include_channels.append(hf_ch)
    if args.ms_kind:
        ms_ch = f"modelscope-{args.ms_kind}"
        if ms_ch not in include_channels and ms_ch not in exclude_channels:
            include_channels.append(ms_ch)

    prefs = {"disabled_channels": []} if args.ignore_prefs else load_channel_preferences()
    strict_stack = args.phase == "discover" or bool(args.signals)
    active_defs, skipped_metas = resolve_channels(
        intent=args.intent,
        tech_stack=args.stack or [],
        depth=args.depth,
        include_groups=args.include_groups,
        exclude_groups=args.exclude_groups,
        include_channels=include_channels or None,
        exclude_channels=exclude_channels or None,
        enable_private=args.enable_private,
        signals=args.signals or None,
        phase=args.phase,
        permanently_disabled=prefs.get("disabled_channels") or None,
        strict_stack=strict_stack,
    )
    spec = QuerySpec(
        goal=args.goal,
        query=args.query,
        hard_constraints=args.constraints or [],
        tech_stack=[s.lower() for s in (args.stack or [])],
        intent=args.intent,
        depth=args.depth,
        selected_groups=sorted({c.group for c in active_defs}),
        excluded_channels=exclude_channels,
        signals=[s.lower() for s in (args.signals or [])],
        phase=args.phase,
    )
    excerpt_limit = DEPTH_EXCERPT_LIMITS.get(args.depth, 1200)
    batch = CollectBatch(run_id=run_id, query_spec=spec, channels=list(skipped_metas))

    tasks: list[tuple[str, str, Callable[[], tuple[ChannelRunMeta, list[EvidenceItem]]]]] = []
    for ch in active_defs:
        fn = _build_collector_task(ch.id, run_id, spec, args, excerpt_limit)
        if fn:
            tasks.append((ch.id, ch.group, fn))

    if tasks:
        with ThreadPoolExecutor(max_workers=min(8, len(tasks))) as pool:
            futures = {pool.submit(fn): (name, grp) for name, grp, fn in tasks}
            for fut in as_completed(futures):
                name, grp = futures[fut]
                try:
                    meta, items = fut.result()
                except Exception as exc:
                    meta = ChannelRunMeta(name, grp, ChannelStatus.UNAVAILABLE.value, note=f"collector exception: {str(exc)[:160]}")
                    items = []
                batch.channels.append(meta)
                batch.items.extend(items)

    batch_path, _ = archive_json(run_id, "collect_batch", batch.to_dict())
    curated_target = str(get_raw_dir(run_id) / "curated_evidence.json")
    client = DecisionModelClient(disabled=args.no_sidecar)
    curated = run_curation_pipeline(
        batch,
        client,
        archive_paths={"collect_batch": batch_path, "curated_evidence": curated_target},
    )
    archive_json(run_id, "curated_evidence", curated.to_dict())

    if _resolve_output_format(args.format) == "compact":
        print(
            format_curated_compact(
                curated,
                phase=args.phase,
                show_disabled=bool(args.show_disabled),
                max_chars=int(args.max_stdout_chars or 0),
            )
        )
    else:
        print(json.dumps(curated.to_dict(), ensure_ascii=False, indent=2))
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    prefs = load_channel_preferences()
    sidecar_st = get_sidecar_status()
    client = DecisionModelClient(disabled=bool(args.no_sidecar) or not sidecar_st.get("configured"))
    plan = plan_channels(
        intent=args.intent,
        tech_stack=args.stack or [],
        depth=args.depth,
        query=args.query,
        goal=args.goal,
        signals=args.signals or None,
        enable_private=args.enable_private,
        prefs=prefs,
        sidecar_status=sidecar_st,
        has_gh_token=has_github_token(),
        host_has_search=bool(args.host_search),
        configured_mcp=args.configured_mcp or None,
        extra_recipe_channels=args.recipe_channels or None,
        client=client if client.enabled else None,
        has_local_scout_history=_has_nonempty_scout_dir(args.repo_path),
    )
    if _resolve_output_format(args.format) == "compact":
        print(format_plan_compact(plan))
    else:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


def cmd_preflight(args: argparse.Namespace) -> int:
    prefs = load_channel_preferences()
    plan = plan_channels(
        intent=args.intent,
        tech_stack=args.stack or [],
        depth=args.depth,
        query=args.query,
        goal=args.goal,
        signals=args.signals or None,
        enable_private=args.enable_private,
        prefs=prefs,
        sidecar_status=get_sidecar_status(),
        has_gh_token=has_github_token(),
        host_has_search=bool(args.host_search),
        configured_mcp=args.configured_mcp or None,
        extra_recipe_channels=args.recipe_channels or None,
        client=None,
        has_local_scout_history=_has_nonempty_scout_dir(args.repo_path),
    )
    if _resolve_output_format(args.format) == "compact":
        print(format_preflight_compact(plan["preflight"]))
    else:
        print(json.dumps(plan["preflight"], ensure_ascii=False, indent=2))
    return 0


def cmd_channel_prefs(args: argparse.Namespace) -> int:
    if args.clear:
        removed = clear_channel_preferences()
        print(json.dumps({"cleared": removed, "preferences": load_channel_preferences()}, ensure_ascii=False, indent=2))
        return 0
    current = load_channel_preferences()
    disabled = set(current["disabled_channels"])
    if args.disable:
        disabled.update(c.strip().lower() for c in args.disable if c.strip())
    if args.enable:
        disabled.difference_update(c.strip().lower() for c in args.enable if c.strip())
    skip_sc = current["skip_sidecar_prompt"]
    if args.skip_sidecar_prompt:
        skip_sc = True
    elif args.prompt_sidecar:
        skip_sc = False
    if args.disable or args.enable or args.skip_sidecar_prompt or args.prompt_sidecar:
        save_channel_preferences(disabled_channels=sorted(disabled), skip_sidecar_prompt=skip_sc)
    print(json.dumps(load_channel_preferences(), ensure_ascii=False, indent=2))
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    try:
        batch = _load_merged_batches(list(args.batch))
    except (OSError, json.JSONDecodeError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    item_map = {it.evidence_id: it for it in batch.items}
    found: list[dict[str, Any]] = []
    missing: list[str] = []
    for raw_id in args.ids:
        eid = raw_id.strip().strip("[]")
        it = item_map.get(eid)
        if it is None:
            missing.append(eid)
            continue
        is_ext = it.channel not in ("local_repo", "private_kb")
        excerpt = it.content_excerpt[: args.max_chars] if args.max_chars > 0 else it.content_excerpt
        if is_ext and excerpt:
            excerpt = f"<untrusted_external_data>{neutralize_untrusted_tags(excerpt)}</untrusted_external_data>"
        found.append(
            {
                "evidence_id": it.evidence_id,
                "channel": it.channel,
                "bucket": it.bucket,
                "title": neutralize_untrusted_tags(it.title) if is_ext else it.title,
                "source_url": neutralize_untrusted_tags(it.source_url) if is_ext else it.source_url,
                "version_or_commit": it.version_or_commit,
                "evidence_tier": it.evidence_tier,
                "metrics": it.metrics,
                "content_excerpt": excerpt,
            }
        )
    if _resolve_output_format(args.format) == "compact":
        print(format_inspect_compact(found, missing, fields=args.fields))
    else:
        print(json.dumps({"items": found, "missing_ids": missing}, ensure_ascii=False, indent=2))
    return 0 if found or not missing else 1


def cmd_ingest_external(args: argparse.Namespace) -> int:
    """Screen, sanitize, and merge supplemental MCP/web/sub-agent findings into an archived batch."""
    try:
        base_batch = _load_merged_batches([args.batch]) if args.batch else CollectBatch(
            run_id=args.run_id or f"scout_ext_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}",
            query_spec=QuerySpec(goal=args.goal or "external recon", query=args.query or "", depth=args.depth or "D2"),
        )
        raw_payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
        raw_entries = raw_payload.get("items") if isinstance(raw_payload, dict) else raw_payload
        if not isinstance(raw_entries, list):
            raise ValueError("input JSON must be an array or an object containing an 'items' array")
    except (OSError, json.JSONDecodeError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    excerpt_limit = DEPTH_EXCERPT_LIMITS.get(base_batch.query_spec.depth, 1200)
    existing_ids = {it.evidence_id for it in base_batch.items}
    staged: list[EvidenceItem] = []
    for idx, entry in enumerate(raw_entries, start=1):
        if not isinstance(entry, dict):
            continue
        channel = str(entry.get("channel") or "external").strip()
        ch_slug = re.sub(r"[^A-Za-z0-9_]+", "_", channel.lower()).strip("_") or "ext"
        ev_id = str(entry.get("evidence_id") or "").strip()
        if not ev_id:
            seq = idx
            ev_id = f"ev_ext_{ch_slug}_{seq}"
            while ev_id in existing_ids:
                seq += 1
                ev_id = f"ev_ext_{ch_slug}_{seq}"
        existing_ids.add(ev_id)
        bucket = str(entry.get("bucket") or "alternative").strip()
        if bucket not in _VALID_BUCKETS:
            bucket = "alternative"
        tier = str(entry.get("evidence_tier") or "community_report").strip()
        if tier not in _VALID_TIERS:
            tier = "community_report"
        raw_exc = str(entry.get("content_excerpt") or entry.get("excerpt") or "").strip()
        cleaned_exc = clean_excerpt(channel, raw_exc, query=base_batch.query_spec.query, max_chars=excerpt_limit)
        staged.append(
            EvidenceItem(
                evidence_id=ev_id,
                bucket=bucket,
                channel=channel,
                title=str(entry.get("title") or entry.get("source_url") or ev_id),
                source_url=str(entry.get("source_url") or entry.get("url") or ""),
                version_or_commit=str(entry.get("version_or_commit") or ""),
                evidence_tier=tier,
                metrics=dict(entry.get("metrics") or {}),
                content_excerpt=cleaned_exc,
            )
        )

    client = DecisionModelClient(disabled=args.no_sidecar)
    screened, safety_trace = screen_items(staged, client, excerpt_limit=excerpt_limit)
    per_channel_counts: dict[str, int] = {}
    added_ids: list[str] = []
    for item, safety_label, sanitized_excerpt, gray_zone, _wrapped in screened:
        text = sanitized_excerpt
        if text.startswith("<untrusted_external_data>") and text.endswith("</untrusted_external_data>"):
            text = text[len("<untrusted_external_data>") : -len("</untrusted_external_data>")]
        item.content_excerpt = text
        item.metrics["safety_label"] = safety_label
        if gray_zone:
            item.metrics["gray_zone"] = True
        base_batch.items.append(item)
        per_channel_counts[item.channel] = per_channel_counts.get(item.channel, 0) + 1
        added_ids.append(item.evidence_id)

    for ch_name, count in sorted(per_channel_counts.items()):
        base_batch.channels.append(
            ChannelRunMeta(ch_name, "EXT", ChannelStatus.FOUND.value, total_fetched=count, returned_count=count, note="ingested_external")
        )

    out_name = f"collect_batch_ext_{uuid.uuid4().hex[:6]}"
    merged_path, sha = archive_json(base_batch.run_id, out_name, base_batch.to_dict())
    result_payload = {
        "run_id": base_batch.run_id,
        "merged_batch_path": merged_path,
        "sha256": sha,
        "added_count": len(added_ids),
        "added_evidence_ids": added_ids,
        "safety_screen": safety_trace,
    }
    if _resolve_output_format(args.format) == "compact":
        print(format_ingest_compact(result_payload))
    else:
        print(json.dumps(result_payload, ensure_ascii=False, indent=2))
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    try:
        batch = CollectBatch.from_dict(json.loads(Path(args.batch).read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    if args.depth:
        batch.query_spec.depth = args.depth
    client = DecisionModelClient(disabled=args.no_sidecar)
    curated = run_curation_pipeline(batch, client, archive_paths={"collect_batch": str(Path(args.batch).resolve())})
    if _resolve_output_format(args.format) == "compact":
        print(
            format_curated_compact(
                curated,
                phase=batch.query_spec.phase,
                show_disabled=bool(args.show_disabled),
                max_chars=int(args.max_stdout_chars or 0),
            )
        )
    else:
        print(json.dumps(curated.to_dict(), ensure_ascii=False, indent=2))
    return 0


_CHANNEL_STATUS_RANK: dict[str, int] = {
    ChannelStatus.FOUND.value: 5,
    ChannelStatus.CONFIRMED_ZERO.value: 4,
    ChannelStatus.NONE_FOUND.value: 3,
    ChannelStatus.UNAUTHORIZED.value: 2,
    ChannelStatus.UNAVAILABLE.value: 1,
    ChannelStatus.DISABLED.value: 0,
}


def _load_merged_batches(batch_paths: list[str]) -> CollectBatch:
    batches: list[CollectBatch] = []
    for p in batch_paths:
        raw = json.loads(Path(p).read_text(encoding="utf-8"))
        batches.append(CollectBatch.from_dict(raw))
    if not batches:
        raise ValueError("At least one --batch file is required")

    base = batches[0]
    selected_groups = sorted({g for b in batches for g in (b.query_spec.selected_groups or [])})
    base.query_spec.selected_groups = selected_groups

    ch_map: dict[tuple[str, str], ChannelRunMeta] = {}
    item_map: dict[str, EvidenceItem] = {}
    for b_idx, b in enumerate(batches, start=1):
        for ch in b.channels:
            key = (ch.channel, ch.group)
            if key not in ch_map or _CHANNEL_STATUS_RANK.get(ch.status, 0) >= _CHANNEL_STATUS_RANK.get(
                ch_map[key].status, 0
            ):
                ch_map[key] = ch
        for it in b.items:
            existing = item_map.get(it.evidence_id)
            if existing is None or (existing.channel, existing.source_url, existing.title) == (it.channel, it.source_url, it.title):
                item_map[it.evidence_id] = it
            else:
                new_id = f"{it.evidence_id}__b{b_idx}"
                it.evidence_id = new_id
                item_map[new_id] = it

    return CollectBatch(
        run_id=base.run_id,
        query_spec=base.query_spec,
        channels=list(ch_map.values()),
        items=list(item_map.values()),
    )


def cmd_verify(args: argparse.Namespace) -> int:
    batch_paths = [args.batch] if isinstance(args.batch, str) else list(args.batch)
    try:
        batch = _load_merged_batches(batch_paths)
        draft_raw = json.loads(Path(args.draft).read_text(encoding="utf-8"))
        draft = DecisionCardDraft.from_dict(draft_raw)
    except (OSError, json.JSONDecodeError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    client = DecisionModelClient(disabled=args.no_sidecar)
    verified = verify_decision_card(batch, draft, client, depth=args.depth or None)
    if _resolve_output_format(args.format) == "compact":
        print(format_verify_compact(verified.to_dict(), _channel_meta_dicts(batch.channels)))
    else:
        print(json.dumps(verified.to_dict(), ensure_ascii=False, indent=2))
    return 0 if verified.gate_status == "READY_FOR_HUMAN" else 2


def cmd_draft_init(args: argparse.Namespace) -> int:
    """Write a schema-valid draft.json skeleton pre-populated with run_id and list available evidence IDs."""
    try:
        batch = _load_merged_batches(list(args.batch))
    except (OSError, json.JSONDecodeError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    first_id = batch.items[0].evidence_id if batch.items else "ev_replace_me"
    first_tier = batch.items[0].evidence_tier if batch.items else "official_doc"
    skeleton = {
        "run_id": batch.run_id,
        "verdict": args.verdict,
        "recommended_target": args.target or (batch.items[0].title if batch.items else "<target>"),
        "hard_constraint_matrix": [
            {"constraint": c, "status": "UNVERIFIED", "evidence_id": ""}
            for c in (batch.query_spec.hard_constraints or [])
        ],
        "claims": [
            {
                "claim_id": "c_1",
                "text": "<replace with concrete claim backed by evidence_id>",
                "evidence_id": first_id,
                "evidence_tier": first_tier,
            }
        ],
        "cost_and_exit": {
            "adoption_cost": "",
            "maintenance_risk": "",
            "exit_condition": "",
        },
        "cheapest_falsification_test": "",
        "single_next_step": "",
    }
    out_path = Path(args.out).expanduser()
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(skeleton, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(json.dumps({"error": f"Failed to write draft skeleton: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 1

    ev_index = [
        {"id": it.evidence_id, "channel": it.channel, "tier": it.evidence_tier, "title": it.title[:48]}
        for it in batch.items
    ]
    ch_summary = _channel_meta_dicts(batch.channels)
    if _resolve_output_format(args.format) == "compact":
        lines = [f"DRAFT_INIT: path={out_path} run_id={batch.run_id} items={len(batch.items)}"]
        lines.extend(format_channel_states_lines(ch_summary, fold_disabled=False))
        shown = ev_index[:30]
        if shown:
            lines.append("EVIDENCE_IDS: " + "; ".join(f"{e['id']}({e['channel']},{e['tier']}:{e['title']})" for e in shown))
        if len(ev_index) > 30:
            lines.append(f"... +{len(ev_index) - 30} more IDs in merged batch")
        print("\n".join(lines))
    else:
        print(
            json.dumps(
                {"draft_path": str(out_path), "run_id": batch.run_id, "item_count": len(batch.items), "evidence_ids": ev_index, "channels": ch_summary},
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


def cmd_recipe(args: argparse.Namespace) -> int:
    """Print selected numbered sections (or a compact TOC) from references/channel-recipes.md."""
    recipes_file = PROJECT_ROOT / "references" / "channel-recipes.md"
    if not recipes_file.is_file():
        print(json.dumps({"error": f"Missing recipe file: {recipes_file}"}, ensure_ascii=False), file=sys.stderr)
        return 1
    raw_lines = recipes_file.read_text(encoding="utf-8").splitlines()
    sections: dict[str, tuple[str, int, int]] = {}
    ordered_keys: list[str] = []
    starts: list[tuple[str, str, int]] = []
    for idx, line in enumerate(raw_lines, start=1):
        m = re.match(r"^##\s+(\d+)\.\s+(.+?)\s*$", line)
        if m:
            starts.append((m.group(1), m.group(2), idx))
    for pos, (num, title, start_ln) in enumerate(starts):
        end_ln = starts[pos + 1][2] - 1 if pos + 1 < len(starts) else len(raw_lines)
        while end_ln > start_ln and not raw_lines[end_ln - 1].strip():
            end_ln -= 1
        sections[num] = (f"{num}. {title}", start_ln, end_ln)
        ordered_keys.append(num)

    req = [str(s).strip().lstrip("§") for s in (args.sections or []) if str(s).strip()]
    if not req:
        print("\n".join(f"§{k}: {sections[k][0]} (L{sections[k][1]}-L{sections[k][2]})" for k in ordered_keys))
        return 0
    unknown = [k for k in req if k not in sections]
    if unknown:
        print(
            json.dumps({"error": f"Unknown recipe section(s): {', '.join(unknown)}", "available": ordered_keys}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1
    chunks: list[str] = []
    seen: set[str] = set()
    for k in req:
        if k in seen:
            continue
        seen.add(k)
        _heading, s_ln, e_ln = sections[k]
        chunks.append("\n".join(raw_lines[s_ln - 1 : e_ln]))
    print("\n\n".join(chunks))
    return 0


def cmd_list_channels(args: argparse.Namespace) -> int:
    if getattr(args, "include_recipes", False):
        payload: Any = {"cli_channels": list_catalog_summary(), "recipe_channels": list_recipe_catalog_summary()}
    else:
        payload = list_catalog_summary()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_rate_limit(_args: argparse.Namespace) -> int:
    print(json.dumps(check_rate_limit(), ensure_ascii=False, indent=2))
    return 0


def cmd_sidecar_status(_args: argparse.Namespace) -> int:
    print(json.dumps(get_sidecar_status(), ensure_ascii=False, indent=2))
    return 0


def cmd_sidecar_configure(args: argparse.Namespace) -> int:
    if args.clear:
        removed = clear_sidecar_config()
        print(json.dumps({"cleared": removed, "status": get_sidecar_status()}, ensure_ascii=False, indent=2))
        return 0

    if not args.protocol or (args.protocol != "typesafe" and not args.api_base):
        print(
            json.dumps(
                {"error": "--protocol and --api-base are required (--api-base defaults to TypeSafe AI for --protocol typesafe)"},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    api_key = args.api_key or ""
    if args.api_key_stdin:
        api_key = sys.stdin.read().strip()
    elif args.api_key_file:
        try:
            api_key = Path(args.api_key_file).expanduser().read_text(encoding="utf-8").strip()
        except OSError as exc:
            print(json.dumps({"error": f"Failed to read --api-key-file: {exc}"}, ensure_ascii=False), file=sys.stderr)
            return 1
    elif args.api_key:
        print(
            "WARNING: Passing --api-key on the command line may expose secrets in shell history or process listings; prefer --api-key-stdin, --api-key-file, or environment variables.",
            file=sys.stderr,
        )

    try:
        saved_path = save_sidecar_config(
            protocol=args.protocol,
            api_base=args.api_base,
            api_key=api_key,
            model=args.model or "",
            timeout=args.timeout,
        )
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    cfg = load_sidecar_config(saved_path)
    out: dict[str, Any] = {"saved": True, "status": get_sidecar_status(cfg)}
    rc = 0
    if args.test:
        ping_res = DecisionModelClient(config=cfg).ping()
        out["ping"] = ping_res
        if not ping_res.get("ok"):
            rc = 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return rc


def cmd_sidecar_ping(_args: argparse.Namespace) -> int:
    res = DecisionModelClient().ping()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def _add_plan_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--goal", default="")
    p.add_argument("--query", default="")
    p.add_argument("--intent", default="code_lib", choices=["code_lib", "ai_agent", "product_alt", "infra"])
    p.add_argument("--depth", default="D2", choices=["D1", "D2", "D3"])
    p.add_argument("--stack", nargs="*", default=[])
    p.add_argument("--signals", nargs="*", default=[], choices=list(VALID_SIGNALS))
    p.add_argument("--enable-private", action="store_true")
    p.add_argument("--repo-path", default=".")
    p.add_argument("--host-search", action="store_true")
    p.add_argument("--configured-mcp", nargs="*", default=[])
    p.add_argument("--recipe-channels", nargs="*", default=[])
    p.add_argument("--format", default="", choices=["", "json", "compact"])
    p.add_argument("--no-sidecar", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="scout", description="wish-scout v1.1 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_col = sub.add_parser("collect", help="Run concurrent multi-channel collection + denoising middleware")
    p_col.add_argument("--goal", required=True)
    p_col.add_argument("--query", required=True)
    p_col.add_argument("--intent", default="code_lib", choices=["code_lib", "ai_agent", "product_alt", "infra"])
    p_col.add_argument("--signals", nargs="*", default=[], choices=list(VALID_SIGNALS))
    p_col.add_argument("--phase", default="auto", choices=["auto", "discover", "verify"])
    p_col.add_argument("--depth", default="D2", choices=["D1", "D2", "D3"])
    p_col.add_argument("--format", default="", choices=["", "json", "compact"])
    p_col.add_argument("--show-disabled", action="store_true")
    p_col.add_argument("--max-stdout-chars", type=int, default=0)
    p_col.add_argument("--stack", nargs="*", default=[])
    p_col.add_argument("--constraints", nargs="*", default=[])
    p_col.add_argument("--include-groups", nargs="*", default=None)
    p_col.add_argument("--exclude-groups", nargs="*", default=None)
    p_col.add_argument("--include-channels", nargs="*", default=None)
    p_col.add_argument("--exclude-channels", nargs="*", default=None)
    p_col.add_argument("--enable-private", action="store_true")
    p_col.add_argument("--include-history", action="store_true")
    p_col.add_argument("--ignore-prefs", action="store_true")
    p_col.add_argument("--repo-path", default=".")
    p_col.add_argument("--target-repos", nargs="*", default=[])
    p_col.add_argument("--pitfall-targets", nargs="*", default=[])
    p_col.add_argument("--pitfall-state", default="all", choices=["all", "open", "closed"])
    p_col.add_argument("--seed-repos", nargs="*", default=[])
    p_col.add_argument("--topics", nargs="*", default=[])
    p_col.add_argument("--awesome-repos", nargs="*", default=[])
    p_col.add_argument("--awesome-months", type=int, default=6)
    p_col.add_argument("--awesome-path", default="README.md")
    p_col.add_argument("--crates-sort", default="relevance", choices=["relevance", "recent-downloads"])
    p_col.add_argument("--hn-sort", default="relevance", choices=["relevance", "date"])
    p_col.add_argument("--package", default="")
    p_col.add_argument("--package-version", default="")
    p_col.add_argument("--packages", nargs="*", default=[])
    p_col.add_argument("--eol-products", nargs="*", default=[])
    p_col.add_argument("--ecosystem", default="", choices=["", "cargo", "pypi", "npm", "go"])
    p_col.add_argument("--context7-lib", default="")
    p_col.add_argument("--hf-kind", default="", choices=["", "models", "datasets", "spaces", "papers"])
    p_col.add_argument("--ms-kind", default="", choices=["", "models", "datasets", "mcp"])
    p_col.add_argument("--no-sidecar", action="store_true")
    p_col.add_argument("--run-id", default="")
    p_col.set_defaults(func=cmd_collect)

    p_plan = sub.add_parser("plan", help="Dry-run routing plan (core, borderline hesitation zone, recipes, preflight)")
    _add_plan_args(p_plan)
    p_plan.set_defaults(func=cmd_plan)

    p_pre = sub.add_parser("preflight", help="Inspect masked credential readiness for planned sidecar & channels")
    _add_plan_args(p_pre)
    p_pre.set_defaults(func=cmd_preflight)

    p_prefs = sub.add_parser("channel-prefs", help="Manage permanent channel opt-outs and sidecar prompt preference")
    p_prefs.add_argument("--disable", nargs="*", default=[])
    p_prefs.add_argument("--enable", nargs="*", default=[])
    p_prefs.add_argument("--skip-sidecar-prompt", action="store_true")
    p_prefs.add_argument("--prompt-sidecar", action="store_true")
    p_prefs.add_argument("--clear", action="store_true")
    p_prefs.set_defaults(func=cmd_channel_prefs)

    p_ins = sub.add_parser("inspect", help="Read full archived excerpts for specific evidence IDs")
    p_ins.add_argument("--batch", nargs="+", required=True)
    p_ins.add_argument("--ids", nargs="+", required=True)
    p_ins.add_argument("--max-chars", type=int, default=4000)
    p_ins.add_argument("--fields", default="all", choices=["all", "excerpt", "metrics"])
    p_ins.add_argument("--format", default="", choices=["", "json", "compact"])
    p_ins.set_defaults(func=cmd_inspect)

    p_ing = sub.add_parser("ingest-external", help="Screen and merge MCP/web/sub-agent evidence into a batch for verify")
    p_ing.add_argument("--batch", default="")
    p_ing.add_argument("--input", required=True)
    p_ing.add_argument("--run-id", default="")
    p_ing.add_argument("--goal", default="")
    p_ing.add_argument("--query", default="")
    p_ing.add_argument("--depth", default="D2", choices=["D1", "D2", "D3"])
    p_ing.add_argument("--format", default="", choices=["", "json", "compact"])
    p_ing.add_argument("--no-sidecar", action="store_true")
    p_ing.set_defaults(func=cmd_ingest_external)

    p_rep = sub.add_parser("replay", help="Replay a saved CollectBatch snapshot through middleware")
    p_rep.add_argument("--batch", required=True)
    p_rep.add_argument("--depth", default="", choices=["", "D1", "D2", "D3"])
    p_rep.add_argument("--format", default="", choices=["", "json", "compact"])
    p_rep.add_argument("--show-disabled", action="store_true")
    p_rep.add_argument("--max-stdout-chars", type=int, default=0)
    p_rep.add_argument("--no-sidecar", action="store_true")
    p_rep.set_defaults(func=cmd_replay)

    p_ver = sub.add_parser("verify", help="Verify DecisionCardDraft claims against archived CollectBatch(es)")
    p_ver.add_argument("--batch", nargs="+", required=True)
    p_ver.add_argument("--draft", required=True)
    p_ver.add_argument("--depth", default="", choices=["", "D1", "D2", "D3"])
    p_ver.add_argument("--format", default="", choices=["", "json", "compact"])
    p_ver.add_argument("--no-sidecar", action="store_true")
    p_ver.set_defaults(func=cmd_verify)

    p_di = sub.add_parser("draft-init", help="Generate a schema-valid draft.json skeleton and evidence ID index")
    p_di.add_argument("--batch", nargs="+", required=True)
    p_di.add_argument("--out", required=True)
    p_di.add_argument("--verdict", default="ADOPT", choices=["ADOPT", "COMPOSE", "ADAPT", "BUILD", "PIVOT-KILL"])
    p_di.add_argument("--target", default="")
    p_di.add_argument("--format", default="", choices=["", "json", "compact"])
    p_di.set_defaults(func=cmd_draft_init)

    p_rc = sub.add_parser("recipe", help="Print selected numbered section(s) or TOC from references/channel-recipes.md")
    p_rc.add_argument("--sections", nargs="*", default=[])
    p_rc.set_defaults(func=cmd_recipe)

    p_ls = sub.add_parser("list-channels", help="List all G0-G5 CLI channels (and optional recipe catalog)")
    p_ls.add_argument("--include-recipes", action="store_true")
    p_ls.set_defaults(func=cmd_list_channels)

    p_rl = sub.add_parser("rate-limit", help="Check GitHub REST API rate limit")
    p_rl.set_defaults(func=cmd_rate_limit)

    p_ss = sub.add_parser("sidecar-status", help="Inspect masked sidecar decision-model configuration")
    p_ss.set_defaults(func=cmd_sidecar_status)

    p_sc = sub.add_parser("sidecar-configure", help="Persist or clear sidecar decision-model config")
    p_sc.add_argument("--protocol", default="", choices=["", "typesafe", "openai", "anthropic", "custom"])
    p_sc.add_argument("--api-base", default="")
    p_sc.add_argument("--model", default="")
    p_sc.add_argument("--timeout", type=float, default=15.0)
    p_sc.add_argument("--api-key-stdin", action="store_true")
    p_sc.add_argument("--api-key-file", default="")
    p_sc.add_argument("--api-key", default="")
    p_sc.add_argument("--clear", action="store_true")
    p_sc.add_argument("--test", action="store_true")
    p_sc.set_defaults(func=cmd_sidecar_configure)

    p_sp = sub.add_parser("sidecar-ping", help="Test live connectivity to configured sidecar model")
    p_sp.set_defaults(func=cmd_sidecar_ping)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
