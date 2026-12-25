"""G1/G4 Collector: npm, crates.io, ecosyste.ms, deps.dev v3 + OSV, Scorecard, endoflife.date v1."""
from __future__ import annotations

import re
import urllib.parse
from typing import Any

from cli.collectors.base import http_get_json, http_post_json
from cli.collectors.github import validate_github_repo
from cli.schemas import ChannelRunMeta, ChannelStatus, EvidenceItem
from cli.storage.raw_archive import archive_json

SCORECARD_KEY_CHECKS = (
    "Maintained",
    "Vulnerabilities",
    "Branch-Protection",
    "Code-Review",
    "Dependency-Update-Tool",
    "Token-Permissions",
    "Dangerous-Workflow",
)

ECO_MAP = {
    "cargo": ("cargo", "crates.io", "crates.io"),
    "rust": ("cargo", "crates.io", "crates.io"),
    "npm": ("npm", "npm", "npmjs.org"),
    "js": ("npm", "npm", "npmjs.org"),
    "ts": ("npm", "npm", "npmjs.org"),
    "node": ("npm", "npm", "npmjs.org"),
    "pypi": ("pypi", "PyPI", "pypi.org"),
    "python": ("pypi", "PyPI", "pypi.org"),
    "go": ("go", "Go", "proxy.golang.org"),
}


def parse_package_spec(raw: str, default_eco: str = "", default_version: str = "") -> tuple[str, str, str]:
    """Parse '[eco:]pkg[@version]' (supporting scoped npm names like '@scope/pkg@1.2.3')."""
    text = (raw or "").strip()
    eco = default_eco.strip().lower()
    if ":" in text and not text.startswith("@"):
        maybe_eco, rest = text.split(":", 1)
        if re.match(r"^[A-Za-z][A-Za-z0-9._-]{1,20}$", maybe_eco.strip()) and rest.strip():
            eco = maybe_eco.strip().lower()
            text = rest.strip()
    version = default_version.strip()
    at_idx = text.rfind("@")
    if at_idx > 0:
        pkg = text[:at_idx].strip()
        version = text[at_idx + 1 :].strip() or version
    else:
        pkg = text
    return eco, pkg, version


def _normalize_repo_url(url: str) -> str:
    if not url:
        return ""
    cleaned = re.sub(r"^git\+", "", url.strip())
    cleaned = re.sub(r"^git://github\.com/", "https://github.com/", cleaned)
    cleaned = re.sub(r"\.git$", "", cleaned)
    return cleaned


def collect_npm(run_id: str, query: str, size: int = 8, excerpt_limit: int = 1200) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "npm"
    url = f"https://registry.npmjs.org/-/v1/search?text={urllib.parse.quote(query)}&size={size}"
    data, status, _, note = http_get_json(url)
    if status != ChannelStatus.FOUND or not isinstance(data, dict) or not isinstance(data.get("objects"), list):
        return ChannelRunMeta(channel, "G1", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "missing objects array"), []

    raw_path, sha = archive_json(run_id, channel, data)
    objs = data.get("objects", [])
    if not objs:
        return ChannelRunMeta(channel, "G1", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    seen: set[str] = set()
    items: list[EvidenceItem] = []
    for entry in objs:
        pkg = entry.get("package") or {}
        name = pkg.get("name") or "unknown"
        if name in seen:
            continue
        seen.add(name)
        links = pkg.get("links") or {}
        downloads = (entry.get("downloads") or {}).get("weekly")
        items.append(
            EvidenceItem(
                evidence_id=f"ev_npm_{len(items) + 1}",
                bucket="evergreen",
                channel=channel,
                title=name,
                source_url=_normalize_repo_url(links.get("repository") or links.get("npm") or ""),
                version_or_commit=pkg.get("version", ""),
                evidence_tier="source_metadata",
                metrics={
                    "date": (pkg.get("date") or "")[:10],
                    "weekly_downloads": downloads if downloads is not None else "UNKNOWN",
                    "dependents": entry.get("dependents") if entry.get("dependents") is not None else "UNKNOWN",
                },
                content_excerpt=(pkg.get("description") or "")[:excerpt_limit],
            )
        )
    return (
        ChannelRunMeta(channel, "G1", ChannelStatus.FOUND.value, total_fetched=int(data.get("total") or len(items)), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha),
        items,
    )


def collect_crates(
    run_id: str,
    query: str,
    sort: str = "relevance",
    per_page: int = 8,
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "crates"
    sort_q = "&sort=recent-downloads" if sort == "recent-downloads" else ""
    url = f"https://crates.io/api/v1/crates?q={urllib.parse.quote(query)}{sort_q}&per_page={per_page}"
    data, status, _, note = http_get_json(url)
    if status != ChannelStatus.FOUND or not isinstance(data, dict) or not isinstance(data.get("crates"), list):
        return ChannelRunMeta(channel, "G1", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "missing crates array"), []

    raw_path, sha = archive_json(run_id, channel, data)
    crates = data.get("crates", [])
    if not crates:
        return ChannelRunMeta(channel, "G1", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    seen: set[str] = set()
    items: list[EvidenceItem] = []
    for c in crates:
        cid = str(c.get("id") or c.get("name") or "")
        if cid and cid in seen:
            continue
        if cid:
            seen.add(cid)
        items.append(
            EvidenceItem(
                evidence_id=f"ev_crates_{len(items) + 1}",
                bucket="evergreen",
                channel=channel,
                title=c.get("name", "unknown"),
                source_url=c.get("repository") or f"https://crates.io/crates/{c.get('name')}",
                version_or_commit=c.get("max_stable_version") or c.get("newest_version") or "",
                evidence_tier="source_metadata",
                metrics={"recent_downloads": c.get("recent_downloads", 0), "updated_at": (c.get("updated_at") or "")[:10]},
                content_excerpt=(c.get("description") or "")[:excerpt_limit],
            )
        )
    return (
        ChannelRunMeta(channel, "G1", ChannelStatus.FOUND.value, total_fetched=int((data.get("meta") or {}).get("total") or len(items)), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha),
        items,
    )


def collect_ecosystems(
    run_id: str,
    package_name: str,
    ecosystem: str = "",
    excerpt_limit: int = 1200,
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "ecosystems"
    token = package_name.strip().split()[0] if package_name.strip() else ""
    if not token:
        return ChannelRunMeta(channel, "G1", ChannelStatus.DISABLED.value, note="requires --package for exact lookup"), []

    eco_q = f"&ecosystem={urllib.parse.quote(ecosystem)}" if ecosystem else ""
    url = f"https://packages.ecosyste.ms/api/v1/packages/lookup?name={urllib.parse.quote(token)}{eco_q}"
    data, status, _, note = http_get_json(url)
    if status != ChannelStatus.FOUND or not isinstance(data, list):
        return ChannelRunMeta(channel, "G1", status.value if status != ChannelStatus.FOUND else ChannelStatus.UNAVAILABLE.value, note=note or "expected array"), []

    raw_path, sha = archive_json(run_id, channel, data)
    if not data:
        return ChannelRunMeta(channel, "G1", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    items = [
        EvidenceItem(
            evidence_id=f"ev_eco_{idx}",
            bucket="evergreen",
            channel=channel,
            title=f"{p.get('ecosystem')}:{p.get('name')}",
            source_url=p.get("repository_url") or p.get("registry_url") or p.get("homepage") or "",
            version_or_commit=p.get("latest_release_number") or "",
            evidence_tier="source_metadata",
            metrics={
                "licenses": p.get("licenses") or "unknown",
                "dependent_packages": p.get("dependent_packages_count", "UNKNOWN"),
                "dependent_repos": p.get("dependent_repos_count", "UNKNOWN"),
            },
            content_excerpt=(p.get("description") or "")[:excerpt_limit],
        )
        for idx, p in enumerate(data[:6], start=1)
    ]
    return ChannelRunMeta(channel, "G1", ChannelStatus.FOUND.value, total_fetched=len(data), returned_count=len(items), raw_archive_path=raw_path, raw_sha256=sha), items


def collect_deps_and_osv(
    run_id: str,
    ecosystem: str,
    package: str,
    version: str = "",
) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "deps"
    if not package.strip():
        return ChannelRunMeta(channel, "G4", ChannelStatus.DISABLED.value, note="requires --package"), []

    eco_key = (ecosystem or "").strip().lower()
    if eco_key and eco_key not in ECO_MAP:
        return (
            ChannelRunMeta(
                channel,
                "G4",
                ChannelStatus.DISABLED.value,
                note=f"unsupported ecosystem '{ecosystem}' (supported: cargo, npm, pypi, go)",
            ),
            [],
        )
    deps_eco, osv_eco, reg = ECO_MAP.get(eco_key, ("npm", "npm", "npmjs.org"))
    enc_pkg = urllib.parse.quote(package, safe="")

    # 1. ecosyste.ms package reverse-dependency & status
    eco_url = f"https://packages.ecosyste.ms/api/v1/registries/{reg}/packages/{enc_pkg}"
    eco_data, eco_status, eco_code, eco_note = http_get_json(eco_url, not_found_as_zero=True)

    # 2. deps.dev GA v3
    deps_pkg_url = f"https://api.deps.dev/v3/systems/{deps_eco}/packages/{enc_pkg}"
    deps_pkg_data, deps_status, deps_code, deps_note = http_get_json(deps_pkg_url, not_found_as_zero=True)

    resolved_ver = version.strip()
    if not resolved_ver and deps_status == ChannelStatus.FOUND and isinstance(deps_pkg_data, dict):
        versions = deps_pkg_data.get("versions") or []
        default_v = next((v for v in versions if isinstance(v, dict) and v.get("isDefault")), None)
        chosen = default_v or (versions[-1] if versions else None)
        if isinstance(chosen, dict):
            resolved_ver = str((chosen.get("versionKey") or {}).get("version") or "")

    deps_ver_data = None
    deps_ver_status = ChannelStatus.DISABLED
    if resolved_ver:
        deps_ver_url = f"https://api.deps.dev/v3/systems/{deps_eco}/packages/{enc_pkg}/versions/{urllib.parse.quote(resolved_ver, safe='')}"
        deps_ver_data, deps_ver_status, _, _ = http_get_json(deps_ver_url, not_found_as_zero=True)

    # 3. OSV.dev exact-version check (only when user locked a version)
    osv_data = None
    osv_status = ChannelStatus.DISABLED
    osv_note = ""
    if version.strip():
        osv_data, osv_status, _, osv_note = http_post_json(
            "https://api.osv.dev/v1/query",
            {"version": version.strip(), "package": {"name": package, "ecosystem": osv_eco}},
        )
        if isinstance(osv_data, dict) and ("error" in osv_data or "message" in osv_data):
            osv_status = ChannelStatus.UNAVAILABLE
            osv_note = str(osv_data.get("message") or osv_data.get("error"))
            osv_data = None

    statuses = [eco_status, deps_status]
    if version.strip():
        statuses.append(osv_status)

    if ChannelStatus.FOUND not in statuses:
        if all(s == ChannelStatus.CONFIRMED_ZERO for s in statuses if s != ChannelStatus.DISABLED):
            return ChannelRunMeta(channel, "G4", ChannelStatus.CONFIRMED_ZERO.value, note="package not indexed in ecosyste.ms/deps.dev"), []
        return ChannelRunMeta(channel, "G4", ChannelStatus.UNAVAILABLE.value, note=f"eco={eco_note or eco_code}; deps={deps_note or deps_code}; osv={osv_note}"), []

    bundle = {
        "ecosystems": eco_data,
        "deps_dev_pkg": deps_pkg_data,
        "deps_dev_ver": deps_ver_data,
        "osv": osv_data,
        "locked_version": version.strip(),
        "note": "Direct version only; transitive tree excluded.",
    }
    raw_path, sha = archive_json(run_id, f"deps-{re.sub(r'[^A-Za-z0-9._-]+', '_', package)}", bundle)

    vulns = (osv_data or {}).get("vulns") if isinstance(osv_data, dict) else None
    licenses = (deps_ver_data or {}).get("licenses") if isinstance(deps_ver_data, dict) else []
    advisory_keys = (deps_ver_data or {}).get("advisoryKeys") if isinstance(deps_ver_data, dict) else []
    dep_pkgs = (eco_data or {}).get("dependent_packages_count") if isinstance(eco_data, dict) else "UNKNOWN"
    dep_repos = (eco_data or {}).get("dependent_repos_count") if isinstance(eco_data, dict) else "UNKNOWN"

    parts = [
        f"ecosystem={deps_eco}",
        f"ver={resolved_ver or 'unpinned'}",
        f"licenses={','.join(licenses) if licenses else '-'}",
        f"deps_dev_advisories={len(advisory_keys or [])}",
        f"dependent_packages={dep_pkgs}",
        f"dependent_repos={dep_repos}",
    ]
    if version.strip():
        if osv_status == ChannelStatus.FOUND and isinstance(vulns, list):
            parts.append(f"osv_direct_advisories={len(vulns)}")
        else:
            parts.append(f"osv=unavailable({osv_note})")
    else:
        parts.append("osv=skipped(no_locked_version)")
    parts.append("transitive_tree=excluded")

    item = EvidenceItem(
        evidence_id=f"ev_deps_{deps_eco}_{re.sub(r'[^A-Za-z0-9._-]+', '_', package)}",
        bucket="health",
        channel=channel,
        title=f"deps+OSV: {deps_eco}:{package}@{resolved_ver or 'unpinned'}",
        source_url=f"https://deps.dev/{deps_eco}/{enc_pkg}",
        version_or_commit=resolved_ver or "unpinned",
        evidence_tier="official_doc",
        metrics={
            "ecosystem": deps_eco,
            "licenses": licenses or [],
            "deps_dev_advisories": len(advisory_keys or []),
            "dependent_packages": dep_pkgs,
            "dependent_repos": dep_repos,
            "osv_vuln_count": len(vulns) if isinstance(vulns, list) else "not_checked_unpinned",
            "osv_ids": [v.get("id") for v in (vulns or [])[:5] if isinstance(v, dict)],
        },
        content_excerpt=" | ".join(parts),
    )
    return ChannelRunMeta(channel, "G4", ChannelStatus.FOUND.value, total_fetched=1, returned_count=1, raw_archive_path=raw_path, raw_sha256=sha), [item]


def collect_scorecard(run_id: str, repo_full_name: str) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "scorecard"
    valid_repo = validate_github_repo(repo_full_name)
    if not valid_repo:
        return ChannelRunMeta(channel, "G4", ChannelStatus.UNAVAILABLE.value, note=f"invalid GitHub repo format: {repo_full_name[:60]}"), []
    repo_full_name = valid_repo
    url = f"https://api.scorecard.dev/projects/github.com/{repo_full_name}"
    data, status, _, note = http_get_json(url, not_found_as_zero=True)
    if status != ChannelStatus.FOUND:
        return ChannelRunMeta(channel, "G4", status.value, note=note), []
    if not isinstance(data, dict) or not isinstance(data.get("checks"), list) or not isinstance(data.get("score"), (int, float)):
        return ChannelRunMeta(channel, "G4", ChannelStatus.UNAVAILABLE.value, note="invalid Scorecard snapshot schema"), []

    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", repo_full_name)
    raw_path, sha = archive_json(run_id, f"scorecard-{slug}", data)

    checks_map: dict[str, Any] = {}
    for chk in data.get("checks") or []:
        if not isinstance(chk, dict):
            continue
        name = chk.get("name")
        if name in SCORECARD_KEY_CHECKS:
            sc = chk.get("score")
            checks_map[name] = "UNKNOWN" if (sc is None or sc < 0) else f"{sc}/10"

    checks_str = " | ".join(f"{k}={checks_map[k]}" for k in SCORECARD_KEY_CHECKS if k in checks_map)
    item = EvidenceItem(
        evidence_id=f"ev_scorecard_{slug}",
        bucket="health",
        channel=channel,
        title=f"OpenSSF Scorecard: {repo_full_name}",
        source_url=f"https://scorecard.dev/viewer/?uri=github.com/{repo_full_name}",
        version_or_commit=(data.get("repo") or {}).get("commit", ""),
        evidence_tier="official_doc",
        metrics={"score": data.get("score"), "date": (data.get("date") or "")[:10], "checks": checks_map},
        content_excerpt=f"Score={data.get('score')}/10 date={(data.get('date') or '')[:10]} | {checks_str}",
    )
    return ChannelRunMeta(channel, "G4", ChannelStatus.FOUND.value, total_fetched=1, returned_count=1, raw_archive_path=raw_path, raw_sha256=sha), [item]


def collect_eol(run_id: str, product: str) -> tuple[ChannelRunMeta, list[EvidenceItem]]:
    channel = "eol"
    slug = product.strip().lower().split()[0] if product.strip() else ""
    if not slug:
        return ChannelRunMeta(channel, "G4", ChannelStatus.CONFIRMED_ZERO.value, note="empty product slug"), []

    url = f"https://endoflife.date/api/v1/products/{urllib.parse.quote(slug)}"
    data, status, _, note = http_get_json(url, not_found_as_zero=True)
    if status != ChannelStatus.FOUND:
        return ChannelRunMeta(channel, "G4", status.value, note=note), []

    releases = (data.get("result") or {}).get("releases") if isinstance(data, dict) else None
    if not isinstance(releases, list):
        return ChannelRunMeta(channel, "G4", ChannelStatus.UNAVAILABLE.value, note="invalid eol v1 response schema"), []

    raw_path, sha = archive_json(run_id, f"eol-{slug}", data)
    if not releases:
        return ChannelRunMeta(channel, "G4", ChannelStatus.CONFIRMED_ZERO.value, raw_archive_path=raw_path, raw_sha256=sha), []

    summaries: list[str] = []
    for rel in releases[:6]:
        if not isinstance(rel, dict):
            continue
        is_eol = rel.get("isEol")
        is_maint = rel.get("isMaintained")
        if is_eol is True:
            state = "EOL; maintained" if is_maint is True else "EOL"
        elif is_eol is False:
            state = "Active" if is_maint is True else "Not maintained"
        else:
            state = "Maintained; EOL unknown" if is_maint is True else "UNKNOWN"
        label = rel.get("label") or rel.get("name") or "-"
        latest_name = (rel.get("latest") or {}).get("name") or "-"
        lts = " LTS" if rel.get("isLts") else ""
        eol_from = rel.get("eolFrom") or "-"
        summaries.append(f"{label}({latest_name}{lts}): {state}, eolFrom={eol_from}")

    latest = releases[0] if isinstance(releases[0], dict) else {}
    item = EvidenceItem(
        evidence_id=f"ev_eol_{re.sub(r'[^A-Za-z0-9._-]+', '_', slug)}",
        bucket="health",
        channel=channel,
        title=f"EOL: {slug}",
        source_url=f"https://endoflife.date/{slug}",
        version_or_commit=str(latest.get("name") or latest.get("label") or ""),
        evidence_tier="official_doc",
        metrics={
            "cycle": latest.get("label") or latest.get("name"),
            "is_eol": latest.get("isEol"),
            "is_maintained": latest.get("isMaintained"),
            "eol_from": latest.get("eolFrom"),
            "is_lts": latest.get("isLts"),
        },
        content_excerpt=" | ".join(summaries),
    )
    return ChannelRunMeta(channel, "G4", ChannelStatus.FOUND.value, total_fetched=len(releases), returned_count=1, raw_archive_path=raw_path, raw_sha256=sha), [item]
