"""Offline collector unit tests covering audited endpoints, 6-state honesty, multi-repo & safety."""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
CLI_ROOT = ROOT / "skills/wish-scout"
if str(CLI_ROOT) not in sys.path:
    sys.path.insert(0, str(CLI_ROOT))

from cli.collectors.academic_docs import collect_arxiv, collect_context7  # noqa: E402
from cli.collectors.base import http_get_json, scoped_headers  # noqa: E402
from cli.collectors.ecosystem_ai import (  # noqa: E402
    collect_clawhub,
    collect_hf,
    collect_hn,
    collect_lobsters,
    collect_mcp_registry,
    collect_modelscope,
    collect_selfhst,
)
from cli.collectors.github import (  # noqa: E402
    _reset_gh_token_cache,
    check_rate_limit,
    collect_awesome_diff,
    collect_awesome_list,
    collect_github_inspect,
    collect_github_pitfalls,
    collect_github_repos,
    collect_github_topics,
)
from cli.collectors.local_repo import collect_local_repo, collect_private_kb  # noqa: E402
from cli.collectors.registries import (  # noqa: E402
    collect_crates,
    collect_deps_and_osv,
    collect_eol,
    collect_npm,
    collect_scorecard,
    parse_package_spec,
)
from cli.schemas import ChannelStatus  # noqa: E402


class _FakeHTTPResponse:
    def __init__(self, body: str, status: int = 200, content_type: str = "application/json"):
        self._body = body.encode("utf-8")
        self.status = status
        self.headers = {"Content-Type": content_type}

    def read(self, size: int = -1) -> bytes:
        return self._body if size is None or size < 0 else self._body[:size]

    def getcode(self) -> int:
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _make_http_error(url: str, code: int, reason: str = "Error", headers: dict | None = None) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, reason, headers or {}, io.BytesIO(b""))


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self._restore_env)
        os.environ["SCOUT_RAW_DIR"] = str(Path(self.tmp.name) / "raw")
        os.environ["SCOUT_CACHE_DIR"] = str(Path(self.tmp.name) / "cache")
        os.environ.pop("GITHUB_TOKEN", None)
        os.environ.pop("GH_TOKEN", None)
        os.environ.pop("CONTEXT7_API_KEY", None)
        _reset_gh_token_cache()

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self._orig_env)
        _reset_gh_token_cache()

    def test_scoped_headers_and_html_challenge_handling(self):
        gh_hdr = scoped_headers("https://api.github.com/repos/a/b", github_token="tok-gh", context7_key="tok-c7")
        self.assertEqual(gh_hdr.get("Authorization"), "Bearer tok-gh")
        other_hdr = scoped_headers("https://evil.example.com/repos/a/b", github_token="tok-gh", context7_key="tok-c7")
        self.assertNotIn("Authorization", other_hdr)
        c7_hdr = scoped_headers("https://context7.com/api/v2/libs/search", github_token="tok-gh", context7_key="tok-c7")
        self.assertEqual(c7_hdr.get("Authorization"), "Bearer tok-c7")

        with patch("cli.collectors.base._OPENER.open", return_value=_FakeHTTPResponse("<!doctype html><html>Cloudflare</html>", 200, "text/html")):
            data, st, code, note = http_get_json("https://example.com/api")
            self.assertIsNone(data)
            self.assertEqual(st, ChannelStatus.UNAVAILABLE)
            self.assertEqual(code, 200)
            self.assertIn("HTML", note)

        with patch("cli.collectors.base._OPENER.open", side_effect=_make_http_error("https://api.github.com/x", 429, "Too Many", {"X-RateLimit-Remaining": "0"})):
            data, st, code, note = http_get_json("https://api.github.com/x")
            self.assertEqual(st, ChannelStatus.UNAVAILABLE)
            self.assertEqual(code, 429)
            self.assertIn("remaining=0", note)

        with patch("cli.collectors.base._OPENER.open", side_effect=_make_http_error("https://example.com/x", 404, "Not Found")):
            _, st_search, _, _ = http_get_json("https://example.com/x", not_found_as_zero=False)
            _, st_lookup, _, _ = http_get_json("https://example.com/x", not_found_as_zero=True)
            self.assertEqual(st_search, ChannelStatus.UNAVAILABLE)
            self.assertEqual(st_lookup, ChannelStatus.CONFIRMED_ZERO)

    def test_selfhst_object_schema_and_malformed_rejection(self):
        # Malformed list payload (old bug) MUST return unavailable, never found
        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=([], ChannelStatus.FOUND, 200, "")):
            meta, items = collect_selfhst("r1", "uptime")
            self.assertEqual(meta.status, ChannelStatus.UNAVAILABLE.value)
            self.assertEqual(items, [])

        payload = {
            "entries": [
                {"name": "Uptime Kuma", "description": "Self-hosted monitoring tool", "tags": ["1"], "alternatives": ["pingdom"], "source": "https://github.com/louislam/uptime-kuma"},
                {"name": "Other", "description": "Unrelated app", "tags": [], "alternatives": []},
            ],
            "tags": {"1": {"name": "Monitoring"}},
            "alternatives": {"pingdom": {"name": "Pingdom"}},
        }
        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=(payload, ChannelStatus.FOUND, 200, "")):
            meta, items = collect_selfhst("r2", "monitoring")
            self.assertEqual(meta.status, ChannelStatus.FOUND.value)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].title, "Uptime Kuma")
            self.assertIn("Monitoring", items[0].metrics["tags"])
            self.assertIn("Pingdom", items[0].metrics["alternatives"])

    def test_context7_v2_search_and_docs(self):
        def fake_get(url, **_kwargs):
            if "/api/v2/libs/search" in url:
                return (
                    {"results": [{"id": "/quickwit-oss/tantivy", "title": "Tantivy", "totalSnippets": 42, "trustScore": 9.5, "versions": ["v0.22"]}]},
                    ChannelStatus.FOUND,
                    200,
                    "",
                )
            if "/api/v2/context" in url:
                return (
                    {
                        "codeSnippets": [{"codeTitle": "Index", "codeId": "c1", "codeDescription": "Create index", "codeList": [{"language": "rust", "code": "Index::create()"}]}],
                        "infoSnippets": [{"breadcrumb": "Intro", "pageId": "p1", "content": "Overview"}],
                    },
                    ChannelStatus.FOUND,
                    200,
                    "",
                )
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("cli.collectors.academic_docs.http_get_json", side_effect=fake_get):
            m1, i1 = collect_context7("r1", "chinese tokenizer", library_name="tantivy")
            self.assertEqual(m1.status, ChannelStatus.FOUND.value)
            self.assertEqual(i1[0].metrics["library_id"], "/quickwit-oss/tantivy")

            m2, i2 = collect_context7("r1", "create index", library_id="/quickwit-oss/tantivy")
            self.assertEqual(m2.status, ChannelStatus.FOUND.value)
            self.assertEqual(len(i2), 2)
            self.assertEqual(i2[0].evidence_tier, "official_doc")

    def test_modelscope_openapi_v1_models_datasets_and_put_mcp(self):
        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=({"success": True, "data": {"models": [{"id": "qwen/Qwen3", "downloads": 100, "likes": 50, "license": "Apache-2.0", "tasks": ["text-gen"]}], "total": 1}}, ChannelStatus.FOUND, 200, "")) as mock_get:
            m, items = collect_modelscope("r1", "qwen", kind="models")
            self.assertIn("https://modelscope.cn/openapi/v1/models", mock_get.call_args[0][0])
            self.assertEqual(m.status, ChannelStatus.FOUND.value)
            self.assertEqual(items[0].title, "qwen/Qwen3")

        with patch("cli.collectors.ecosystem_ai.http_put_json", return_value=({"success": True, "data": {"mcp_server_list": [{"id": "mcp-1", "chinese_name": "检索服务", "view_count": 12, "description": "desc"}]}}, ChannelStatus.FOUND, 200, "")) as mock_put:
            m_mcp, items_mcp = collect_modelscope("r1", "search", kind="mcp")
            self.assertEqual(mock_put.call_args[0][0], "https://modelscope.cn/openapi/v1/mcp/servers")
            self.assertEqual(m_mcp.status, ChannelStatus.FOUND.value)
            self.assertEqual(items_mcp[0].title, "检索服务")

    def test_eol_v1_scorecard_and_deps_osv_all_ecosystems(self):
        # 404 -> confirmed-zero on eol & scorecard
        with patch("cli.collectors.registries.http_get_json", return_value=(None, ChannelStatus.CONFIRMED_ZERO, 404, "HTTP 404")):
            m_eol, _ = collect_eol("r1", "nonexistent")
            m_sc, _ = collect_scorecard("r1", "a/b")
            self.assertEqual(m_eol.status, ChannelStatus.CONFIRMED_ZERO.value)
            self.assertEqual(m_sc.status, ChannelStatus.CONFIRMED_ZERO.value)

        eol_payload = {"result": {"releases": [{"name": "3.12", "label": "3.12", "latest": {"name": "3.12.7"}, "isLts": False, "isEol": False, "isMaintained": True, "eolFrom": "2028-10-31"}]}}
        with patch("cli.collectors.registries.http_get_json", return_value=(eol_payload, ChannelStatus.FOUND, 200, "")) as m_get:
            m_eol2, i_eol2 = collect_eol("r1", "python")
            self.assertIn("https://endoflife.date/api/v1/products/python", m_get.call_args[0][0])
            self.assertEqual(m_eol2.status, ChannelStatus.FOUND.value)
            self.assertIn("Active", i_eol2[0].content_excerpt)

        sc_payload = {"score": 7.5, "date": "2026-12-01", "repo": {"commit": "abc"}, "checks": [{"name": "Maintained", "score": 10}, {"name": "Branch-Protection", "score": -1}]}
        with patch("cli.collectors.registries.http_get_json", return_value=(sc_payload, ChannelStatus.FOUND, 200, "")):
            m_sc2, i_sc2 = collect_scorecard("r1", "owner/repo")
            self.assertEqual(m_sc2.status, ChannelStatus.FOUND.value)
            self.assertEqual(i_sc2[0].metrics["checks"]["Branch-Protection"], "UNKNOWN")

        def fake_deps_get(url, **_kw):
            if "ecosyste.ms" in url:
                return ({"dependent_packages_count": 120, "dependent_repos_count": 300}, ChannelStatus.FOUND, 200, "")
            if "/v3/systems/pypi/packages/requests/versions/2.31.0" in url:
                return ({"licenses": ["Apache-2.0"], "advisoryKeys": [{"id": "GHSA-1"}]}, ChannelStatus.FOUND, 200, "")
            if "/v3/systems/pypi/packages/requests" in url:
                return ({"versions": [{"versionKey": {"version": "2.31.0"}, "isDefault": True}]}, ChannelStatus.FOUND, 200, "")
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("cli.collectors.registries.http_get_json", side_effect=fake_deps_get), patch(
            "cli.collectors.registries.http_post_json",
            return_value=({"vulns": [{"id": "GHSA-1"}]}, ChannelStatus.FOUND, 200, ""),
        ) as mock_osv:
            m_d, i_d = collect_deps_and_osv("r1", "pypi", "requests", version="2.31.0")
            self.assertEqual(m_d.status, ChannelStatus.FOUND.value)
            self.assertEqual(mock_osv.call_args[0][1]["package"]["ecosystem"], "PyPI")
            self.assertEqual(i_d[0].metrics["osv_vuln_count"], 1)
            self.assertEqual(i_eol2[0].bucket, "health")
            self.assertEqual(i_sc2[0].bucket, "health")
            self.assertEqual(i_d[0].bucket, "health")

    def test_mcp_registry_npm_crates_hf_hn_arxiv(self):
        m_short, _ = collect_mcp_registry("r1", "ai")
        self.assertEqual(m_short.status, ChannelStatus.DISABLED.value)

        mcp_data = {
            "servers": [
                {"server": {"name": "io.github/s1", "version": "1.0.0", "description": "d1", "packages": [{"registryType": "npm", "identifier": "s1", "transport": {"type": "stdio"}}]}},
                {"server": {"name": "io.github/s1", "version": "1.0.0", "description": "dup"}},
            ]
        }
        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=(mcp_data, ChannelStatus.FOUND, 200, "")) as mock_get:
            m_mcp, items_mcp = collect_mcp_registry("r1", "search")
            self.assertIn("version=latest", mock_get.call_args[0][0])
            self.assertEqual(m_mcp.status, ChannelStatus.FOUND.value)
            self.assertEqual(len(items_mcp), 1)
            self.assertIn("package:npm:s1", items_mcp[0].content_excerpt)

        with patch("cli.collectors.registries.http_get_json", return_value=({"objects": [{"package": {"name": "p1", "links": {"repository": "git+https://github.com/a/b.git"}}, "downloads": {"weekly": 500}}], "total": 1}, ChannelStatus.FOUND, 200, "")):
            m_npm, i_npm = collect_npm("r1", "search")
            self.assertEqual(i_npm[0].source_url, "https://github.com/a/b")
            self.assertEqual(i_npm[0].metrics["weekly_downloads"], 500)

        with patch("cli.collectors.registries.http_get_json", return_value=({"crates": [{"name": "tantivy", "max_stable_version": "0.22.0", "recent_downloads": 9000}], "meta": {"total": 1}}, ChannelStatus.FOUND, 200, "")):
            m_cr, i_cr = collect_crates("r1", "tantivy")
            self.assertEqual(m_cr.status, ChannelStatus.FOUND.value)
            self.assertEqual(i_cr[0].title, "tantivy")

        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=([{"paper": {"id": "2601.001", "title": "Fast Search", "summary": "Vector index", "upvotes": 10}, "publishedAt": "2026-12-01"}], ChannelStatus.FOUND, 200, "")):
            m_hf, i_hf = collect_hf("r1", "search", kind="papers")
            self.assertEqual(m_hf.status, ChannelStatus.FOUND.value)
            self.assertEqual(i_hf[0].bucket, "academic")

        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=({"hits": [{"objectID": "1", "story_title": "SQLite", "comment_text": "<p>Watch out &amp; lock!</p>"}], "nbHits": 1}, ChannelStatus.FOUND, 200, "")):
            m_hn, i_hn = collect_hn("r1", "sqlite", mode="pitfalls")
            self.assertEqual(m_hn.status, ChannelStatus.FOUND.value)
            self.assertIn("Watch out & lock!", i_hn[0].content_excerpt)

        err_xml = "<feed xmlns='http://www.w3.org/2005/Atom'><entry><id>https://arxiv.org/api/errors#1</id><summary>bad query</summary></entry></feed>"
        with patch("cli.collectors.academic_docs.http_get_text", return_value=(err_xml, ChannelStatus.FOUND, 200, "")):
            m_ax, _ = collect_arxiv("r1", "ti:search")
            self.assertEqual(m_ax.status, ChannelStatus.UNAVAILABLE.value)

    def test_github_repos_topics_multi_pitfalls_4d_inspect_and_awesome(self):
        with patch("cli.collectors.github.http_get_json", return_value=({"total_count": 10, "incomplete_results": False, "items": []}, ChannelStatus.FOUND, 200, "")):
            m_empty, _ = collect_github_repos("r1", "fts", mode="evergreen")
            self.assertEqual(m_empty.status, ChannelStatus.NONE_FOUND.value)

        def fake_gh(url, *_a, **_kw):
            if "/search/repositories?" in url and ("topic:" in url or "topic%3A" in url):
                return ({"total_count": 2, "items": [{"id": 2, "full_name": "b/other", "stargazers_count": 150, "html_url": "https://github.com/b/other", "description": "Match"}]}, ChannelStatus.FOUND, 200, "")
            if url.endswith("/repos/a/seed"):
                return ({"topics": ["cli", "full-text-search", "rust"]}, ChannelStatus.FOUND, 200, "")
            if "/search/issues?" in url:
                repo = "a/r1" if "a%2Fr1" in url else "b/r2"
                return ({"total_count": 1, "items": [{"number": 9, "title": f"Bug in {repo}", "html_url": "https://github.com/x/y/issues/9", "state": "closed", "state_reason": "completed", "comments": 5, "body": "mem leak"}]}, ChannelStatus.FOUND, 200, "")
            if url.endswith("/repos/a/r1"):
                return ({"full_name": "a/r1", "html_url": "https://github.com/a/r1", "stargazers_count": 1000, "forks_count": 100, "pushed_at": "2026-12-01T00:00:00Z", "created_at": "2020-01-01T00:00:00Z", "default_branch": "main", "archived": False, "license": {"spdx_id": "MIT"}}, ChannelStatus.FOUND, 200, "")
            if "/releases?" in url:
                return (None, ChannelStatus.CONFIRMED_ZERO, 404, "HTTP 404")
            if "/contributors?" in url:
                return ([{"login": "alice", "contributions": 80}, {"login": "bob", "contributions": 20}], ChannelStatus.FOUND, 200, "")
            if url.endswith("/contents"):
                return ([{"name": "README.md", "type": "file"}, {"name": "Cargo.toml", "type": "file"}, {"name": "tests", "type": "dir"}], ChannelStatus.FOUND, 200, "")
            if url.endswith("/contents/Cargo.toml"):
                toml = base64.b64encode(b'[package]\nname = "r1"\n[dependencies]\ntantivy = "0.22"\n').decode("ascii")
                return ({"content": toml}, ChannelStatus.FOUND, 200, "")
            if "/commits?" in url:
                return ([{"commit": {"author": {"date": "2026-12-01T00:00:00Z"}, "message": "feat: fast index"}}], ChannelStatus.FOUND, 200, "")
            if "/issues?" in url:
                return ([{"state": "open"}, {"state": "closed", "pull_request": {}}], ChannelStatus.FOUND, 200, "")
            if url.endswith("/repos/s/awesome/readme"):
                md = "# Search\n- [Tantivy](https://github.com/quickwit-oss/tantivy) - Full-text search in Rust\n"
                return ({"type": "file", "encoding": "base64", "content": base64.b64encode(md.encode()).decode(), "html_url": "https://github.com/s/awesome/blob/main/README.md", "path": "README.md", "sha": "abc123"}, ChannelStatus.FOUND, 200, "")
            if url.endswith("/rate_limit"):
                return ({"resources": {"core": {"remaining": 10, "limit": 60, "reset": 0}, "search": {"remaining": 2, "limit": 10, "reset": 0}}}, ChannelStatus.FOUND, 200, "")
            raise AssertionError(f"Unexpected GH URL: {url}")

        with patch("cli.collectors.github.http_get_json", side_effect=fake_gh):
            m_top, i_top = collect_github_topics("r1", "search", seed_repos=["a/seed"])
            self.assertEqual(m_top.status, ChannelStatus.FOUND.value)
            self.assertEqual(i_top[0].title, "b/other")

            m_pit, i_pit = collect_github_pitfalls("r1", ["a/r1", "b/r2"])
            self.assertEqual(m_pit.status, ChannelStatus.FOUND.value)
            self.assertEqual(len(i_pit), 2)

            m_ins, i_ins = collect_github_inspect("r1", "a/r1", depth="D3")
            self.assertEqual(m_ins.status, ChannelStatus.FOUND.value)
            self.assertEqual(i_ins[0].bucket, "health")
            self.assertEqual(i_ins[0].evidence_tier, "source_code")
            self.assertTrue(i_ins[0].metrics["manifest_verified"])
            self.assertEqual(i_ins[0].metrics["top1_contributor_share_pct"], 80.0)
            self.assertTrue(i_ins[0].metrics["docs_signals"]["tests"])
            self.assertIn("tantivy", i_ins[0].content_excerpt)

            m_aw, i_aw = collect_awesome_list("r1", "s/awesome", query="tantivy")
            self.assertEqual(m_aw.status, ChannelStatus.FOUND.value)
            self.assertEqual(i_aw[0].metrics["origin"], "network")
            m_aw2, _ = collect_awesome_list("r1", "s/awesome", query="tantivy")
            self.assertIn("origin=cache", m_aw2.note)

            rl = check_rate_limit()
            self.assertEqual(rl["status"], "ok")
            self.assertEqual(len(rl["warnings"]), 2)

    def test_local_repo_regex_special_chars_and_private_kb(self):
        repo_dir = Path(self.tmp.name) / "repo"
        repo_dir.mkdir()
        (repo_dir / "main.cpp").write_text("int foo_bar() { return 0; } // c++ parser\n", encoding="utf-8")

        m_local, i_local = collect_local_repo("c++ (parser)", repo_path=str(repo_dir))
        self.assertIn(m_local.status, (ChannelStatus.FOUND.value, ChannelStatus.UNAVAILABLE.value))
        if m_local.status == ChannelStatus.FOUND.value:
            self.assertEqual(i_local[0].evidence_tier, "source_code")

        m_priv, _ = collect_private_kb("notes")
        self.assertEqual(m_priv.status, ChannelStatus.UNAVAILABLE.value)

    def test_audit_regressions_pitfalls_order_topics_local_tiers_and_selfhst(self):
        # 1. gh-pitfalls out-of-order concurrent completion must keep repo:status order deterministic
        barrier = threading.Event()

        def fake_ooo_pitfalls(url, *_a, **_kw):
            if "a/r1" in url or "a%2Fr1" in url:
                barrier.wait(timeout=1.0)
                time.sleep(0.02)
                return (
                    {"total_count": 1, "items": [{"number": 1, "title": "Leak", "html_url": "https://github.com/a/r1/issues/1", "state": "open", "comments": 3, "body": "mem"}]},
                    ChannelStatus.FOUND,
                    200,
                    "",
                )
            if "b/r2" in url or "b%2Fr2" in url:
                barrier.set()
                return ({"total_count": 0, "items": []}, ChannelStatus.FOUND, 200, "")
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("cli.collectors.github.http_get_json", side_effect=fake_ooo_pitfalls):
            m_ooo, items_ooo = collect_github_pitfalls("r_ooo", ["a/r1", "b/r2"])
            self.assertEqual(m_ooo.status, ChannelStatus.FOUND.value)
            self.assertEqual(len(items_ooo), 1)
            self.assertTrue(m_ooo.note.startswith("a/r1:found; b/r2:confirmed-zero"), m_ooo.note)

        # 2. gh-topics skips blind multi-word queries when no seed/topic is given, keeps 2-word topic
        with patch("cli.collectors.github.http_get_json") as mock_gh:
            m_blind, items_blind = collect_github_topics("r_top", "rust embedded full text search")
            self.assertEqual(m_blind.status, ChannelStatus.DISABLED.value)
            self.assertEqual(items_blind, [])
            mock_gh.assert_not_called()

        with patch(
            "cli.collectors.github.http_get_json",
            return_value=({"total_count": 1, "items": [{"id": 9, "full_name": "x/fts", "stargazers_count": 200, "html_url": "https://github.com/x/fts", "description": "fts"}]}, ChannelStatus.FOUND, 200, ""),
        ) as mock_gh2:
            m_ok, items_ok = collect_github_topics("r_top2", "rust vector search")
            self.assertEqual(m_ok.status, ChannelStatus.FOUND.value)
            self.assertEqual(len(items_ok), 1)
            mock_gh2.assert_called_once()

        # 3. local_repo ranks source_code above docs (.md) and multi-token above single-token
        repo_dir = Path(self.tmp.name) / "ranked_repo"
        repo_dir.mkdir()
        (repo_dir / "README.md").write_text("tantivy embedded search rust guide\n", encoding="utf-8")
        (repo_dir / "one.py").write_text("search = True\n", encoding="utf-8")
        (repo_dir / "two.py").write_text("embedded_search = tantivy_index()\n", encoding="utf-8")

        m_rank, i_rank = collect_local_repo("tantivy embedded search", repo_path=str(repo_dir))
        if m_rank.status == ChannelStatus.FOUND.value:
            self.assertEqual(i_rank[0].evidence_tier, "source_code")
            self.assertTrue(i_rank[0].title.startswith("two.py:"))
            doc_hits = [it for it in i_rank if it.title.startswith("README.md:")]
            self.assertTrue(all(it.evidence_tier == "official_doc" for it in doc_hits))

        # 4. selfhst rejects single-word noise on a 4-token query while accepting majority matches
        selfhst_payload = {
            "entries": [
                {"name": "NotePad", "description": "Generic plain text editor", "tags": [], "alternatives": []},
                {"name": "Meili", "description": "Embedded full text search engine", "tags": [], "alternatives": []},
            ],
            "tags": {},
            "alternatives": {},
        }
        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=(selfhst_payload, ChannelStatus.FOUND, 200, "")):
            m_sh, i_sh = collect_selfhst("r_sh", "rust embedded full text search")
            self.assertEqual(m_sh.status, ChannelStatus.FOUND.value)
            self.assertEqual([it.title for it in i_sh], ["Meili"])

    def test_clawhub_awesome_diff_hf_papers_search_lobsters_and_multi_private_kb(self):
        # 1. ClawHub collector
        claw_payload = {
            "results": [
                {
                    "displayName": "Tinyfish",
                    "slug": "tinyfish",
                    "canonicalUrl": "/tinyfish/skills/tinyfish",
                    "install": {"reference": "tinyfish/tinyfish"},
                    "downloads": 6327,
                    "score": 3060,
                    "updatedAt": 1764547200000,
                    "summary": "Web search skill",
                }
            ]
        }
        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=(claw_payload, ChannelStatus.FOUND, 200, "")) as m_claw:
            mc, ic = collect_clawhub("r_ch", "web search")
            self.assertIn("nonSuspiciousOnly=true", m_claw.call_args[0][0])
            self.assertEqual(mc.channel, "clawhub")
            self.assertEqual(mc.status, ChannelStatus.FOUND.value)
            self.assertEqual(ic[0].evidence_id, "ev_clawhub_1")
            self.assertEqual(ic[0].metrics["install_ref"], "tinyfish/tinyfish")

        # 2. awesome-diff prefers add* commits, merges duplicate subjects & computes compare URL
        commits = [
            {"sha": "aaaa11112222", "html_url": "https://github.com/o/a/commit/aaaa", "commit": {"message": "Add FastTool deadbeef", "author": {"date": "2026-12-05T00:00:00Z"}}, "parents": [{"sha": "bbbb11112222"}]},
            {"sha": "bbbb11112222", "html_url": "https://github.com/o/a/commit/bbbb", "commit": {"message": "Add FastTool cafebabe", "author": {"date": "2026-12-01T00:00:00Z"}}, "parents": [{"sha": "cccc11112222"}]},
            {"sha": "cccc11112222", "html_url": "https://github.com/o/a/commit/cccc", "commit": {"message": "chore: build markdown from data", "author": {"date": "2026-11-20T00:00:00Z"}}, "parents": [{"sha": "dddd11112222"}]},
        ]
        with patch("cli.collectors.github.http_get_json", return_value=(commits, ChannelStatus.FOUND, 200, "")):
            md, idiff = collect_awesome_diff("r_ad", "o/a", months=6)
            self.assertEqual(md.status, ChannelStatus.FOUND.value)
            self.assertEqual(len(idiff), 1)
            self.assertEqual(idiff[0].metrics["duplicates"], 2)
            self.assertTrue(idiff[0].metrics["generated_readme"])
            self.assertIn("compare/dddd11112222...aaaa11112222", md.note)

        # 3. hf-papers uses /api/papers/search for keywords, daily_papers for YYYY-MM-DD, and distinct IDs per kind
        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=([{"paper": {"id": "2601.12345", "title": "RAG Pruning", "summary": "Fast pruner."}}], ChannelStatus.FOUND, 200, "")) as m_hfp:
            mp, ip = collect_hf("r_hf", "rag context pruning", kind="papers")
            self.assertIn("huggingface.co/api/papers/search?q=", m_hfp.call_args[0][0])
            self.assertEqual(mp.channel, "hf-papers")
            self.assertEqual(ip[0].evidence_id, "ev_hf_papers_1")
            self.assertEqual(ip[0].evidence_tier, "community_report")

        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=([{"paper": {"id": "2601.12345", "title": "Daily"}}], ChannelStatus.FOUND, 200, "")) as m_hfd:
            collect_hf("r_hf", "2026-12-01", kind="papers")
            self.assertIn("daily_papers?date=2026-12-01", m_hfd.call_args[0][0])

        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=({"success": True, "data": {"datasets": [{"id": "org/ds1", "display_name": "DS1"}]}}, ChannelStatus.FOUND, 200, "")):
            mms, ims = collect_modelscope("r_ms", "rag", kind="datasets")
            self.assertEqual(mms.channel, "modelscope-datasets")
            self.assertEqual(ims[0].evidence_id, "ev_ms_datasets_1")

        # 4. hn-pitfalls appends pitfall terms and strips quoted parent text
        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=({"hits": [{"objectID": "9", "story_title": "Tantivy", "comment_text": "<blockquote>old parent</blockquote><p>Real lock issue here.</p>"}], "nbHits": 1}, ChannelStatus.FOUND, 200, "")) as m_hnp:
            _, ihn = collect_hn("r_hn", "tantivy", mode="pitfalls", target_label="tantivy")
            self.assertIn("alternative", m_hnp.call_args[0][0])
            self.assertNotIn("old parent", ihn[0].content_excerpt)
            self.assertIn("Real lock issue here.", ihn[0].content_excerpt)
            self.assertEqual(ihn[0].evidence_id, "ev_hn_pitfalls_tantivy_1")

        # 5. lobsters moves to G2 and filters by query
        lob_data = [{"title": "Unrelated kernel note", "description_plain": "linux", "tags": ["c"], "score": 50, "comments_url": "https://lobste.rs/s/1"}]
        with patch("cli.collectors.ecosystem_ai.http_get_json", return_value=(lob_data, ChannelStatus.FOUND, 200, "")):
            ml, il = collect_lobsters("r_lb", "rust", query="tantivy")
            self.assertEqual(ml.group, "G2")
            self.assertEqual(ml.status, ChannelStatus.NONE_FOUND.value)
            self.assertEqual(il, [])

        # 6. gh-topics survives failure on first seed repo if second succeeds
        def fake_seed(url, *_a, **_kw):
            if url.endswith("/repos/bad/seed"):
                return (None, ChannelStatus.UNAVAILABLE, 404, "HTTP 404")
            if url.endswith("/repos/good/seed"):
                return ({"topics": ["vector-db"]}, ChannelStatus.FOUND, 200, "")
            return ({"total_count": 1, "items": [{"id": 7, "full_name": "ok/vdb", "stargazers_count": 400, "html_url": "https://github.com/ok/vdb"}]}, ChannelStatus.FOUND, 200, "")

        with patch("cli.collectors.github.http_get_json", side_effect=fake_seed):
            mt, it = collect_github_topics("r_seed", "vector", seed_repos=["bad/seed", "good/seed"])
            self.assertEqual(mt.status, ChannelStatus.FOUND.value)
            self.assertEqual(it[0].title, "ok/vdb")

        # 7. parse_package_spec & multi-dir SCOUT_PRIVATE_KB_DIRS
        self.assertEqual(parse_package_spec("pypi:requests@2.31.0"), ("pypi", "requests", "2.31.0"))
        self.assertEqual(parse_package_spec("@scope/pkg@1.2.3", default_eco="npm"), ("npm", "@scope/pkg", "1.2.3"))
        d1 = Path(self.tmp.name) / "kb1"
        d2 = Path(self.tmp.name) / "kb2"
        d1.mkdir(); d2.mkdir()
        (d1 / "a.md").write_text("incident postmortem tantivy\n", encoding="utf-8")
        (d2 / "b.md").write_text("architecture decision tantivy\n", encoding="utf-8")
        os.environ["SCOUT_PRIVATE_KB_DIRS"] = os.pathsep.join([str(d1), str(d2)])
        mpkb, ipkb = collect_private_kb("tantivy")
        if mpkb.status == ChannelStatus.FOUND.value:
            self.assertEqual(len(ipkb), 2)

    def test_production_hardening_repo_validation_http_limits_and_git_grep_exclusion(self):
        import shutil as _shutil
        import subprocess
        import urllib.request
        from cli.collectors.base import MAX_HTTP_RESPONSE_BYTES, _NoCrossHostAuthRedirectHandler, _UnsafeCollectorRedirectError
        from cli.collectors.github import validate_github_repo

        # 1. GitHub repo slug validator rejects traversal, query injection, extra segments
        self.assertEqual(validate_github_repo("quickwit-oss/tantivy"), "quickwit-oss/tantivy")
        for bad in ("../user/keys", "owner/repo?per_page=100", "owner/repo/extra", "./repo", "owner/..", "owner/repo#frag"):
            self.assertIsNone(validate_github_repo(bad), bad)
        with patch("cli.collectors.github.http_get_json") as mock_gh:
            m_bad, _ = collect_github_inspect("r_sec", "../user/keys")
            self.assertEqual(m_bad.status, ChannelStatus.UNAVAILABLE.value)
            mock_gh.assert_not_called()
            m_aw, _ = collect_awesome_list("r_sec", "owner/repo", target_path="../../etc/passwd")
            self.assertEqual(m_aw.status, ChannelStatus.UNAVAILABLE.value)
            mock_gh.assert_not_called()
        with patch("cli.collectors.registries.http_get_json") as mock_reg:
            m_sc, _ = collect_scorecard("r_sec", "owner/repo?x=1")
            self.assertEqual(m_sc.status, ChannelStatus.UNAVAILABLE.value)
            mock_reg.assert_not_called()

        # 2. HTTP collector rejects oversized responses and HTTPS->HTTP downgrade / ftp redirects
        oversized = _FakeHTTPResponse("x" * (MAX_HTTP_RESPONSE_BYTES + 16), 200, "application/json")
        with patch("cli.collectors.base._OPENER.open", return_value=oversized):
            data, st, _, note = http_get_json("https://example.com/huge")
            self.assertIsNone(data)
            self.assertEqual(st, ChannelStatus.UNAVAILABLE)
            self.assertIn("max size", note)

        rh = _NoCrossHostAuthRedirectHandler()
        req = urllib.request.Request("https://api.github.com/repos/a/b", headers={"Authorization": "Bearer secret", "Cookie": "sid=1"})
        with self.assertRaises(_UnsafeCollectorRedirectError):
            rh.redirect_request(req, None, 302, "Found", {}, "http://api.github.com/repos/a/b")
        with self.assertRaises(_UnsafeCollectorRedirectError):
            rh.redirect_request(req, None, 302, "Found", {}, "ftp://files.example.com/x")
        cross = rh.redirect_request(req, None, 307, "Temp", {}, "https://other.example.com/x")
        self.assertIsNotNone(cross)
        self.assertFalse(cross.has_header("Authorization"))
        self.assertFalse(cross.has_header("Cookie"))

        # 3. git grep fallback respects include_history=False (excludes tracked .scout/)
        if _shutil.which("git"):
            git_repo = Path(self.tmp.name) / "git_only_repo"
            git_repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=git_repo, check=True)
            (git_repo / ".scout").mkdir()
            (git_repo / ".scout" / "old.md").write_text("tantivy secret history\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=git_repo, check=True)
            real_git = _shutil.which("git")
            with patch("cli.collectors.local_repo.shutil.which", side_effect=lambda x: None if x == "rg" else real_git):
                m_no_hist, items_no_hist = collect_local_repo("tantivy", repo_path=str(git_repo), include_history=False)
                self.assertEqual(m_no_hist.status, ChannelStatus.CONFIRMED_ZERO.value)
                self.assertEqual(items_no_hist, [])
                m_with_hist, items_with_hist = collect_local_repo("tantivy", repo_path=str(git_repo), include_history=True)
                self.assertEqual(m_with_hist.status, ChannelStatus.FOUND.value)
                self.assertEqual(len(items_with_hist), 1)

        # 4. Unsupported ecosystem in deps returns disabled instead of silently querying npm
        self.assertEqual(parse_package_spec("maven:org.foo:bar@1.0"), ("maven", "org.foo:bar", "1.0"))
        with patch("cli.collectors.registries.http_get_json") as mock_dep:
            m_unsup, _ = collect_deps_and_osv("r_dep", "maven", "org.foo:bar", version="1.0")
            self.assertEqual(m_unsup.status, ChannelStatus.DISABLED.value)
            mock_dep.assert_not_called()

        # 5. Multi-repo gh-pitfalls never hides unauthorized under confirmed-zero
        def fake_pit(url, *_a, **_kw):
            if "a%2Fr1" in url:
                return ({"total_count": 0, "items": []}, ChannelStatus.FOUND, 200, "")
            return (None, ChannelStatus.UNAUTHORIZED, 401, "HTTP 401")

        with patch("cli.collectors.github.http_get_json", side_effect=fake_pit):
            m_mix, _ = collect_github_pitfalls("r_mix", ["a/r1", "b/r2"])
            self.assertEqual(m_mix.status, ChannelStatus.UNAUTHORIZED.value)


if __name__ == "__main__":
    unittest.main()
