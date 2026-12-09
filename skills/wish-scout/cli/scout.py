#!/usr/bin/env python3
"""wish-scout v1.0 CLI entrypoint (G0-G5 channels, D1/D2/D3 depth, multi-protocol sidecar)."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import json
from pathlib import Path
import sys
from typing import Any, Callable

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cli.collectors.academic_docs import collect_arxiv, collect_context7
from cli.collectors.ecosystem_ai import (
    collect_hf,
    collect_hn,
    collect_lobsters,
    collect_mcp_registry,
    collect_modelscope,
    collect_selfhst,
)
from cli.collectors.github import (
    check_rate_limit,
    collect_awesome_list,
    collect_github_inspect,
    collect_github_pitfalls,
    collect_github_repos,
    collect_github_topics,
)
from cli.collectors.local_repo import collect_local_repo, collect_private_kb
from cli.collectors.registries import (
    collect_crates,
    collect_deps_and_osv,
    collect_ecosystems,
    collect_eol,
    collect_npm,
    collect_scorecard,
)
from cli.config import clear_sidecar_config, get_sidecar_status, load_sidecar_config, save_sidecar_config
from cli.middleware.claim_verifier import verify_decision_card
from cli.middleware.decision_client import DecisionModelClient
from cli.middleware.pipeline import run_curation_pipeline
from cli.routing import DEPTH_EXCERPT_LIMITS, list_catalog_summary, resolve_channels
from cli.schemas import (
    ChannelRunMeta,
    ChannelStatus,
    CollectBatch,
    DecisionCardDraft,
    EvidenceItem,
    QuerySpec,
)
from cli.storage.raw_archive import archive_json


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


def _run_multi_target_channel(
    channel_id: str,
    group: str,
    targets: list[str],
    worker: Callable[[str], tuple[ChannelRunMeta, list[EvidenceItem]]],
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    clean_targets = [t.strip() for t in targets if t.strip()]
    if not clean_targets:
        return ChannelRunMeta(channel_id, group, ChannelStatus.DISABLED.value, note="no targets supplied"), []

    results: list[tuple[str, ChannelRunMeta, list[EvidenceItem]]] = []
    if len(clean_targets) == 1:
        meta, items = worker(clean_targets[0])
        results.append((clean_targets[0], meta, items))
    else:
        with ThreadPoolExecutor(max_workers=min(5, len(clean_targets))) as pool:
            futs = {pool.submit(worker, tgt): tgt for tgt in clean_targets}
            for fut in as_completed(futs):
                tgt = futs[fut]
                meta, items = fut.result()
                results.append((tgt, meta, items))

    all_items: list[EvidenceItem] = []
    metas: list[ChannelRunMeta] = []
    notes: list[str] = []
    for tgt, meta, items in results:
        metas.append(meta)
        all_items.extend(items)
        notes.append(f"{tgt}:{meta.status}" + (f"({meta.note})" if meta.note else ""))

    if all_items:
        agg_status = ChannelStatus.FOUND.value
    elif any(m.status == ChannelStatus.CONFIRMED_ZERO.value for m in metas) and not any(
        m.status == ChannelStatus.UNAVAILABLE.value for m in metas
    ):
        agg_status = ChannelStatus.CONFIRMED_ZERO.value
    elif any(m.status == ChannelStatus.NONE_FOUND.value for m in metas):
        agg_status = ChannelStatus.NONE_FOUND.value
    elif any(m.status == ChannelStatus.UNAUTHORIZED.value for m in metas):
        agg_status = ChannelStatus.UNAUTHORIZED.value
    else:
        agg_status = ChannelStatus.UNAVAILABLE.value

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
        return lambda: collect_local_repo(spec.query, repo_path=args.repo_path, excerpt_limit=excerpt_limit)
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
    if ch_id == "npm":
        return lambda: collect_npm(run_id, spec.query, excerpt_limit=excerpt_limit)
    if ch_id == "crates":
        return lambda: collect_crates(run_id, spec.query, excerpt_limit=excerpt_limit)
    if ch_id == "ecosystems":
        if not args.package.strip():
            return lambda: (
                ChannelRunMeta("ecosystems", "G1", ChannelStatus.DISABLED.value, note="requires --package for exact lookup"),
                [],
            )
        return lambda: collect_ecosystems(
            run_id,
            args.package,
            ecosystem=args.ecosystem,
            excerpt_limit=excerpt_limit,
        )
    if ch_id == "selfhst":
        return lambda: collect_selfhst(run_id, spec.query, excerpt_limit=excerpt_limit)
    if ch_id == "hn-show":
        return lambda: collect_hn(run_id, spec.query, mode="show", excerpt_limit=excerpt_limit)
    if ch_id == "hn-pitfalls":
        return lambda: collect_hn(run_id, spec.query, mode="pitfalls", excerpt_limit=excerpt_limit)
    if ch_id == "lobsters":
        return lambda: collect_lobsters(
            run_id,
            _normalize_lobsters_tag(spec.tech_stack),
            excerpt_limit=excerpt_limit,
        )
    if ch_id == "mcp-registry":
        return lambda: collect_mcp_registry(run_id, spec.query, excerpt_limit=excerpt_limit)
    if ch_id == "hf":
        return lambda: collect_hf(run_id, spec.query, kind=args.hf_kind, excerpt_limit=excerpt_limit)
    if ch_id == "modelscope":
        return lambda: collect_modelscope(run_id, spec.query, kind=args.ms_kind, excerpt_limit=excerpt_limit)
    if ch_id == "arxiv":
        return lambda: collect_arxiv(run_id, spec.query, excerpt_limit=excerpt_limit)
    if ch_id == "context7":
        c7_lib = (args.context7_lib or "").strip()
        if c7_lib.startswith("/"):
            return lambda: collect_context7(run_id, spec.query, library_id=c7_lib, excerpt_limit=excerpt_limit)
        return lambda: collect_context7(run_id, spec.query, library_name=c7_lib, excerpt_limit=excerpt_limit)
    if ch_id == "eol":
        product = _normalize_eol_product(args.package, spec.tech_stack)
        if not product:
            return lambda: (
                ChannelRunMeta("eol", "G4", ChannelStatus.DISABLED.value, note="requires --package or --stack for EOL check"),
                [],
            )
        return lambda: collect_eol(run_id, product)
    if ch_id == "deps":
        if not args.package.strip():
            return lambda: (
                ChannelRunMeta("deps", "G4", ChannelStatus.DISABLED.value, note="requires --package for targeted check"),
                [],
            )
        eco = _infer_ecosystem(args.ecosystem, spec.tech_stack)
        return lambda: collect_deps_and_osv(run_id, eco, args.package, version=args.package_version)
    if ch_id in ("gh-pitfalls", "gh-inspect", "scorecard"):
        repos = [r.strip() for r in (args.target_repos or []) if r.strip()][:5]
        if not repos:
            return lambda c=ch_id: (
                ChannelRunMeta(c, "G4", ChannelStatus.DISABLED.value, note="requires --target-repos (owner/repo) for deep pass"),
                [],
            )
        if ch_id == "gh-pitfalls":
            return lambda: collect_github_pitfalls(run_id, repos, excerpt_limit=excerpt_limit)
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
    run_id = args.run_id or f"scout_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    include_channels = list(args.include_channels or [])
    exclude_channels = list(args.exclude_channels or [])
    if args.awesome_repos and "awesome-list" not in include_channels and "awesome-list" not in exclude_channels:
        include_channels.append("awesome-list")
    if args.context7_lib.strip() and "context7" not in include_channels and "context7" not in exclude_channels:
        include_channels.append("context7")

    active_defs, skipped_metas = resolve_channels(
        intent=args.intent,
        tech_stack=args.stack or [],
        depth=args.depth,
        include_groups=args.include_groups,
        exclude_groups=args.exclude_groups,
        include_channels=include_channels or None,
        exclude_channels=exclude_channels or None,
        enable_private=args.enable_private,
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
    )
    excerpt_limit = DEPTH_EXCERPT_LIMITS.get(args.depth, 1200)
    batch = CollectBatch(run_id=run_id, query_spec=spec, channels=list(skipped_metas))

    tasks: list[tuple[str, Callable[[], tuple[ChannelRunMeta, list[EvidenceItem]]]]] = []
    for ch in active_defs:
        fn = _build_collector_task(ch.id, run_id, spec, args, excerpt_limit)
        if fn:
            tasks.append((ch.id, fn))

    if tasks:
        with ThreadPoolExecutor(max_workers=min(8, len(tasks))) as pool:
            futures = {pool.submit(fn): name for name, fn in tasks}
            for fut in as_completed(futures):
                meta, items = fut.result()
                batch.channels.append(meta)
                batch.items.extend(items)

    batch_path, _ = archive_json(run_id, "collect_batch", batch.to_dict())
    client = DecisionModelClient(disabled=args.no_sidecar)
    curated = run_curation_pipeline(batch, client, archive_paths={"collect_batch": batch_path})
    curated_path, _ = archive_json(run_id, "curated_evidence", curated.to_dict())
    curated.archive_paths["curated_evidence"] = curated_path
    # Re-write curated_evidence with its own path included
    archive_json(run_id, "curated_evidence", curated.to_dict())

    print(json.dumps(curated.to_dict(), ensure_ascii=False, indent=2))
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    batch = CollectBatch.from_dict(json.loads(Path(args.batch).read_text(encoding="utf-8")))
    if args.depth:
        batch.query_spec.depth = args.depth
    client = DecisionModelClient(disabled=args.no_sidecar)
    curated = run_curation_pipeline(batch, client, archive_paths={"collect_batch": str(Path(args.batch).resolve())})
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
    for b in batches:
        for ch in b.channels:
            key = (ch.channel, ch.group)
            if key not in ch_map or _CHANNEL_STATUS_RANK.get(ch.status, 0) >= _CHANNEL_STATUS_RANK.get(
                ch_map[key].status, 0
            ):
                ch_map[key] = ch
        for it in b.items:
            item_map[it.evidence_id] = it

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
    print(json.dumps(verified.to_dict(), ensure_ascii=False, indent=2))
    return 0 if verified.gate_status == "READY_FOR_HUMAN" else 2


def cmd_list_channels(_args: argparse.Namespace) -> int:
    print(json.dumps(list_catalog_summary(), ensure_ascii=False, indent=2))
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="scout", description="wish-scout v1.0 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_col = sub.add_parser("collect", help="Run concurrent multi-channel collection + middleware")
    p_col.add_argument("--goal", required=True)
    p_col.add_argument("--query", required=True)
    p_col.add_argument("--intent", default="code_lib", choices=["code_lib", "ai_agent", "product_alt", "infra"])
    p_col.add_argument("--depth", default="D2", choices=["D1", "D2", "D3"])
    p_col.add_argument("--stack", nargs="*", default=[])
    p_col.add_argument("--constraints", nargs="*", default=[])
    p_col.add_argument("--include-groups", nargs="*", default=None)
    p_col.add_argument("--exclude-groups", nargs="*", default=None)
    p_col.add_argument("--include-channels", nargs="*", default=None)
    p_col.add_argument("--exclude-channels", nargs="*", default=None)
    p_col.add_argument("--enable-private", action="store_true")
    p_col.add_argument("--repo-path", default=".")
    p_col.add_argument("--target-repos", nargs="*", default=[])
    p_col.add_argument("--seed-repos", nargs="*", default=[])
    p_col.add_argument("--awesome-repos", nargs="*", default=[])
    p_col.add_argument("--package", default="")
    p_col.add_argument("--package-version", default="")
    p_col.add_argument("--ecosystem", default="", choices=["", "cargo", "pypi", "npm", "go"])
    p_col.add_argument("--context7-lib", default="")
    p_col.add_argument("--hf-kind", default="models", choices=["models", "datasets", "spaces", "papers"])
    p_col.add_argument("--ms-kind", default="models", choices=["models", "datasets", "mcp"])
    p_col.add_argument("--no-sidecar", action="store_true")
    p_col.add_argument("--run-id", default="")
    p_col.set_defaults(func=cmd_collect)

    p_rep = sub.add_parser("replay", help="Replay a saved CollectBatch snapshot through middleware")
    p_rep.add_argument("--batch", required=True)
    p_rep.add_argument("--depth", default="", choices=["", "D1", "D2", "D3"])
    p_rep.add_argument("--no-sidecar", action="store_true")
    p_rep.set_defaults(func=cmd_replay)

    p_ver = sub.add_parser("verify", help="Verify DecisionCardDraft claims against archived CollectBatch(es)")
    p_ver.add_argument("--batch", nargs="+", required=True)
    p_ver.add_argument("--draft", required=True)
    p_ver.add_argument("--depth", default="", choices=["", "D1", "D2", "D3"])
    p_ver.add_argument("--no-sidecar", action="store_true")
    p_ver.set_defaults(func=cmd_verify)

    p_ls = sub.add_parser("list-channels", help="List all G0-G5 channels")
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
