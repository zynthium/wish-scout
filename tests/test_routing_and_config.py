"""Unit tests for G0-G5 routing, sidecar config security, and temp/cache dir isolation."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI_ROOT = ROOT / "skills/wish-scout"
if str(CLI_ROOT) not in sys.path:
    sys.path.insert(0, str(CLI_ROOT))

from cli.config import (  # noqa: E402
    DEFAULT_SIDECAR_TIMEOUT,
    DEFAULT_TYPESAFE_API_BASE,
    DEFAULT_TYPESAFE_MODEL,
    clear_channel_preferences,
    clear_sidecar_config,
    get_sidecar_status,
    is_loopback_host,
    load_channel_preferences,
    load_sidecar_config,
    save_channel_preferences,
    save_sidecar_config,
    validate_api_base,
)
from cli.routing import (  # noqa: E402
    CHANNEL_CATALOG,
    build_preflight_report,
    list_catalog_summary,
    plan_channels,
    resolve_channels,
)
from cli.scout import _normalize_eol_product, _normalize_lobsters_tag  # noqa: E402
from cli.storage.cache import get_cache_dir, load_cached_json, save_cached_json  # noqa: E402
from cli.storage.raw_archive import archive_json, get_raw_base_dir  # noqa: E402


class RoutingAndConfigTests(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self._restore_env)
        for key in (
            "SCOUT_SIDECAR_CONFIG",
            "SCOUT_PREFS_CONFIG",
            "SCOUT_DECISION_PROTOCOL",
            "SCOUT_DECISION_API_BASE",
            "SCOUT_DECISION_API_URL",
            "SCOUT_DECISION_API_KEY",
            "TYPESAFE_API_KEY",
            "SCOUT_DECISION_MODEL",
            "SCOUT_DECISION_TIMEOUT",
            "SCOUT_RAW_DIR",
            "SCOUT_CACHE_DIR",
            "SCOUT_PRIVATE_KB_DIRS",
            "SCOUT_PRIVATE_KB_DIR",
        ):
            os.environ.pop(key, None)

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_channel_routing_precedence_and_gates(self):
        active, skipped = resolve_channels(
            intent="code_lib",
            tech_stack=["rust"],
            depth="D1",
            include_groups=["G0", "G1", "G4", "G5"],
            exclude_channels=["gh-topics"],
            enable_private=False,
        )
        active_ids = {c.id for c in active}
        skipped_map = {m.channel: (m.status, m.note) for m in skipped}

        self.assertIn("crates", active_ids)
        self.assertNotIn("npm", active_ids)
        self.assertIn("arxiv", active_ids)
        self.assertIn("context7", active_ids)
        self.assertEqual(skipped_map["gh-topics"], ("disabled", "excluded_by_user"))
        self.assertEqual(skipped_map["private_kb"], ("unauthorized", "requires_explicit_enable_private"))
        self.assertEqual(skipped_map["gh-pitfalls"], ("disabled", "skipped_by_depth_D1"))
        self.assertEqual(skipped_map["lobsters"], ("disabled", "opt_in_channel"))
        self.assertEqual(skipped_map["awesome-list"], ("disabled", "opt_in_channel"))

        # Opt-in + private enable + D2
        active2, skipped2 = resolve_channels(
            intent="code_lib",
            tech_stack=["ts"],
            depth="D2",
            include_channels=["lobsters", "awesome-list"],
            enable_private=True,
        )
        active_ids2 = {c.id for c in active2}
        self.assertIn("private_kb", active_ids2)
        self.assertIn("lobsters", active_ids2)
        self.assertIn("awesome-list", active_ids2)
        self.assertIn("npm", active_ids2)
        self.assertNotIn("crates", active_ids2)
        self.assertIn("gh-inspect", active_ids2)
        self.assertIn("deps", active_ids2)

        catalog = list_catalog_summary()
        self.assertGreaterEqual(len(catalog), 20)

    def test_sidecar_config_permissions_env_override_and_masking(self):
        cfg_file = Path(self.tmp.name) / "cfg" / "sidecar.json"
        os.environ["SCOUT_SIDECAR_CONFIG"] = str(cfg_file)

        # Missing model for openai/anthropic must fail
        with self.assertRaises(ValueError):
            save_sidecar_config("openai", "https://api.openai.com/v1", api_key="sk-secret", model="")
        with self.assertRaises(ValueError):
            save_sidecar_config("anthropic", "https://api.anthropic.com", api_key="sk-ant", model="")
        with self.assertRaises(ValueError):
            save_sidecar_config("invalid", "https://example.com", model="x")
        with self.assertRaises(ValueError):
            save_sidecar_config("custom", "ftp://example.com")

        saved = save_sidecar_config(
            "openai",
            "https://api.openai.com/v1",
            api_key="sk-super-secret-value",
            model="gpt-4o-mini",
            timeout=12.0,
        )
        self.assertEqual(saved, cfg_file)
        if os.name == "posix":
            mode = stat.S_IMODE(saved.stat().st_mode)
            self.assertEqual(mode, 0o600)

        cfg = load_sidecar_config()
        self.assertEqual(cfg.protocol, "openai")
        self.assertEqual(cfg.api_base, "https://api.openai.com/v1")
        self.assertEqual(cfg.model, "gpt-4o-mini")
        self.assertEqual(cfg.api_key, "sk-super-secret-value")
        self.assertEqual(cfg.source, "file")

        status = get_sidecar_status(cfg)
        self.assertTrue(status["configured"])
        self.assertTrue(status["api_key_present"])
        self.assertNotIn("api_key", status)
        self.assertNotIn("sk-super-secret-value", json.dumps(status))

        # Env overrides file
        os.environ["SCOUT_DECISION_PROTOCOL"] = "anthropic"
        os.environ["SCOUT_DECISION_MODEL"] = "claude-3-5-haiku-latest"
        cfg_env = load_sidecar_config()
        self.assertEqual(cfg_env.protocol, "anthropic")
        self.assertEqual(cfg_env.model, "claude-3-5-haiku-latest")
        self.assertEqual(cfg_env.source, "file+env")

        # SCOUT_DECISION_API_URL alias defaults to custom
        os.environ.pop("SCOUT_DECISION_PROTOCOL")
        os.environ.pop("SCOUT_DECISION_MODEL")
        os.environ["SCOUT_DECISION_API_URL"] = "http://localhost:8000/v1/decide"
        clear_sidecar_config()
        cfg_url_alias = load_sidecar_config()
        self.assertEqual(cfg_url_alias.protocol, "custom")
        self.assertEqual(cfg_url_alias.api_base, "http://localhost:8000/v1/decide")
        self.assertEqual(cfg_url_alias.source, "env")

    def test_typesafe_defaults_auto_detection_and_endpoint_security(self):
        cfg_file = Path(self.tmp.name) / "cfg" / "sidecar.json"
        os.environ["SCOUT_SIDECAR_CONFIG"] = str(cfg_file)

        # Endpoint security checks: reject plaintext non-loopback HTTP & embedded creds
        with self.assertRaises(ValueError):
            validate_api_base("http://api.typesafe.ai/v1")
        with self.assertRaises(ValueError):
            validate_api_base("https://user:pass@api.typesafe.ai/v1")
        self.assertTrue(is_loopback_host("localhost"))
        self.assertTrue(is_loopback_host("127.0.0.1"))
        self.assertTrue(is_loopback_host("::1"))
        self.assertEqual(validate_api_base("http://127.0.0.1:8080/v1"), "http://127.0.0.1:8080/v1")

        # TYPESAFE_API_KEY alone auto-detects typesafe defaults
        os.environ["TYPESAFE_API_KEY"] = "jv_live_env_test"
        cfg_auto = load_sidecar_config()
        self.assertEqual(cfg_auto.protocol, "typesafe")
        self.assertEqual(cfg_auto.api_base, DEFAULT_TYPESAFE_API_BASE)
        self.assertEqual(cfg_auto.model, DEFAULT_TYPESAFE_MODEL)
        self.assertEqual(cfg_auto.api_key, "jv_live_env_test")
        self.assertEqual(cfg_auto.source, "env")

        # Saved openai config is NOT hijacked by ambient TYPESAFE_API_KEY
        save_sidecar_config("openai", "https://api.openai.com/v1", api_key="sk-oa", model="gpt-4o-mini")
        cfg_oa = load_sidecar_config()
        self.assertEqual(cfg_oa.protocol, "openai")
        self.assertEqual(cfg_oa.api_key, "sk-oa")

        # Saving typesafe without api_base/model populates defaults
        clear_sidecar_config()
        os.environ.pop("TYPESAFE_API_KEY")
        save_sidecar_config("typesafe", api_key="jv_live_saved")
        cfg_ts = load_sidecar_config()
        self.assertEqual(cfg_ts.protocol, "typesafe")
        self.assertEqual(cfg_ts.api_base, DEFAULT_TYPESAFE_API_BASE)
        self.assertEqual(cfg_ts.model, DEFAULT_TYPESAFE_MODEL)
        self.assertTrue(get_sidecar_status(cfg_ts)["configured"])

        # OpenRouter Decisions URL auto-detects typesafe
        clear_sidecar_config()
        os.environ["SCOUT_DECISION_API_URL"] = "https://openrouter.ai/api/alpha/decisions"
        cfg_or = load_sidecar_config()
        self.assertEqual(cfg_or.protocol, "typesafe")
        self.assertEqual(cfg_or.model, DEFAULT_TYPESAFE_MODEL)

    def test_default_raw_and_cache_dirs_never_pollute_cwd(self):
        with tempfile.TemporaryDirectory() as empty_cwd:
            orig_cwd = os.getcwd()
            os.chdir(empty_cwd)
            try:
                raw_base = get_raw_base_dir()
                cache_dir = get_cache_dir()
                self.assertFalse(raw_base.is_relative_to(Path(empty_cwd).resolve()))
                self.assertFalse(cache_dir.is_relative_to(Path(empty_cwd).resolve()))

                os.environ["SCOUT_RAW_DIR"] = str(Path(self.tmp.name) / "raw")
                os.environ["SCOUT_CACHE_DIR"] = str(Path(self.tmp.name) / "cache")
                path_str, sha = archive_json("test_run", "unit", {"hello": "world"})
                self.assertTrue(Path(path_str).is_file())
                self.assertEqual(len(sha), 64)

                save_cached_json("k1", {"ok": True})
                self.assertEqual(load_cached_json("k1"), {"ok": True})
                self.assertFalse((Path(empty_cwd) / ".scout").exists())
            finally:
                os.chdir(orig_cwd)

    def test_timeout_default_and_stack_aliases(self):
        self.assertEqual(DEFAULT_SIDECAR_TIMEOUT, 15.0)
        os.environ["SCOUT_SIDECAR_CONFIG"] = str(Path(self.tmp.name) / "nonexistent.json")
        cfg_default = load_sidecar_config()
        self.assertEqual(cfg_default.timeout, 15.0)

        self.assertEqual(_normalize_lobsters_tag(["ts"]), "javascript")
        self.assertEqual(_normalize_lobsters_tag(["js"]), "javascript")
        self.assertEqual(_normalize_lobsters_tag(["golang"]), "go")
        self.assertEqual(_normalize_lobsters_tag(["cargo"]), "rust")
        self.assertEqual(_normalize_eol_product("", ["ts"]), "nodejs")
        self.assertEqual(_normalize_eol_product("", ["golang"]), "go")
        self.assertEqual(_normalize_eol_product("Cargo", ["rust"]), "rust")
        self.assertEqual(_normalize_eol_product("", ["pg"]), "postgresql")

    def test_yaml_catalog_sync_phase_split_prefs_and_preflight(self):
        import re

        yaml_text = (CLI_ROOT / "references/channel-routing.yaml").read_text(encoding="utf-8")
        yaml_ids = re.findall(r'-\s*\{\s*id:\s*"([^"]+)"', yaml_text)
        code_ids = [c.id for c in CHANNEL_CATALOG]
        self.assertEqual(yaml_ids, code_ids, "channel-routing.yaml drifted from cli/routing.py CHANNEL_CATALOG")

        # Remote typesafe without api_key must NOT report configured=True; loopback may
        os.environ["SCOUT_SIDECAR_CONFIG"] = str(Path(self.tmp.name) / "empty_sidecar.json")
        os.environ["SCOUT_DECISION_PROTOCOL"] = "typesafe"
        self.assertFalse(get_sidecar_status()["configured"])
        os.environ["SCOUT_DECISION_API_BASE"] = "http://127.0.0.1:8088/v1"
        self.assertTrue(get_sidecar_status()["configured"])
        os.environ.pop("SCOUT_DECISION_PROTOCOL")
        os.environ.pop("SCOUT_DECISION_API_BASE")

        # Preferences save/load/clear
        prefs_file = Path(self.tmp.name) / "prefs.json"
        os.environ["SCOUT_PREFS_CONFIG"] = str(prefs_file)
        save_channel_preferences(disabled_channels=["tavily", "product-hunt"], skip_sidecar_prompt=True)
        loaded_prefs = load_channel_preferences()
        self.assertEqual(loaded_prefs["disabled_channels"], ["product-hunt", "tavily"])
        self.assertTrue(loaded_prefs["skip_sidecar_prompt"])
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(prefs_file.stat().st_mode), 0o600)

        # Phase discover defers verify channels, strict_stack avoids blind npm+crates, legacy alias resolves
        active_d, skipped_d = resolve_channels(
            intent="code_lib",
            tech_stack=[],
            depth="D2",
            include_channels=["hf", "github-topics"],
            phase="discover",
            strict_stack=True,
        )
        act_ids = {c.id for c in active_d}
        skip_map = {m.channel: m.note for m in skipped_d}
        self.assertIn("hf-models", act_ids)
        self.assertIn("gh-topics", act_ids)
        self.assertEqual(skip_map["hn-pitfalls"], "deferred_to_verify_phase")
        self.assertEqual(skip_map["gh-inspect"], "deferred_to_verify_phase")
        self.assertEqual(skip_map["context7"], "deferred_to_verify_phase")
        self.assertEqual(skip_map["npm"], "no_matching_tech_stack")
        self.assertEqual(skip_map["crates"], "no_matching_tech_stack")

        # Plan surfaces borderline hesitation zone for ai_agent and prompts for sidecar across all depths unless opted out
        plan = plan_channels(
            intent="ai_agent",
            tech_stack=["python"],
            depth="D1",
            query="mcp server search",
            goal="中文 MCP 检索服务",
            prefs={"disabled_channels": [], "skip_sidecar_prompt": False},
            sidecar_status={"configured": False},
        )
        self.assertIn("mcp-registry", plan["core_channels"])
        self.assertIn("modelscope-mcp", plan["core_channels"])
        self.assertTrue(plan["borderline_channels"])
        self.assertEqual([x["id"] for x in plan["preflight"]["tier_a_required"]], ["sidecar"])
        self.assertTrue(plan["needs_confirmation"])

        # Opting out via skip_sidecar_prompt suppresses the tier_a sidecar prompt
        plan_opted_out = plan_channels(
            intent="code_lib",
            tech_stack=["rust"],
            depth="D1",
            query="embedded search",
            goal="Rust embedded search library",
            prefs={"disabled_channels": [], "skip_sidecar_prompt": True},
            sidecar_status={"configured": False},
        )
        self.assertFalse(plan_opted_out["preflight"]["tier_a_required"])
        rec_core_ids = {r["id"] for r in plan_opted_out["recipe_core"]}
        rec_border_ids = {r["id"] for r in plan_opted_out["recipe_borderline"]}
        self.assertIn("stdlib-baseline", rec_core_ids)
        self.assertNotIn("reddit", rec_core_ids)
        self.assertIn("awesome-meta", rec_border_ids)
        self.assertTrue(plan_opted_out["recipe_section_lines"])

        # Optional sidecar signal_route honors calibrated core/weak bands and respects negations
        class _StubSignalClient:
            enabled = True

            def decide(self, task, payload):
                assert task == "signal_route"
                return {"scores": {"model_weights": 0.08, "benchmarks": 0.86, "academic_sota": 0.55}}

        plan_sig = plan_channels(
            intent="code_lib",
            tech_stack=["python"],
            depth="D2",
            query="rule ocr",
            goal="不要大模型，做传统规则 OCR 并对比基准速度",
            prefs={"disabled_channels": [], "skip_sidecar_prompt": True},
            sidecar_status={"configured": True, "protocol": "typesafe", "model": "jev-latest"},
            client=_StubSignalClient(),
        )
        self.assertEqual(plan_sig["signal_routing_mode"], "decision_model")
        self.assertIn("benchmarks", plan_sig["core_signals"])
        self.assertIn("academic_sota", plan_sig["weak_signals"])
        self.assertNotIn("model_weights", plan_sig["core_signals"])

        # General-user zero-assumption check: no env/MCP/repo/.scout/signal => empty tier_b_private_consent
        plan_clean = plan_channels(
            intent="code_lib",
            tech_stack=["python"],
            depth="D2",
            query="pdf table extraction",
            goal="Extract tables from local PDF files",
            prefs={"disabled_channels": [], "skip_sidecar_prompt": True},
            sidecar_status={"configured": False},
            has_local_scout_history=False,
        )
        self.assertEqual(plan_clean["preflight"]["tier_b_private_consent"], [])
        self.assertFalse(plan_clean["needs_confirmation"])

        # Configured SCOUT_PRIVATE_KB_DIRS surfaces private_kb in tier_b_private_consent unless authorized
        kb_dir = Path(self.tmp.name) / "my_kb"
        kb_dir.mkdir()
        os.environ["SCOUT_PRIVATE_KB_DIRS"] = str(kb_dir)
        plan_kb = plan_channels(
            intent="code_lib",
            tech_stack=["python"],
            depth="D2",
            query="pdf table extraction",
            goal="Extract tables from local PDF files",
            prefs={"disabled_channels": [], "skip_sidecar_prompt": True},
            sidecar_status={"configured": False},
        )
        self.assertEqual([x["id"] for x in plan_kb["preflight"]["tier_b_private_consent"]], ["private_kb"])
        plan_kb_auth = plan_channels(
            intent="code_lib",
            tech_stack=["python"],
            depth="D2",
            query="pdf table extraction",
            goal="Extract tables from local PDF files",
            enable_private=True,
            prefs={"disabled_channels": [], "skip_sidecar_prompt": True},
            sidecar_status={"configured": False},
        )
        self.assertEqual(plan_kb_auth["preflight"]["tier_b_private_consent"], [])
        self.assertIn("private_kb", [x["id"] for x in plan_kb_auth["preflight"]["ready"]])
        os.environ.pop("SCOUT_PRIVATE_KB_DIRS", None)

        # Connected notes/wiki MCP alias still requires per-run consent before use
        plan_mcp = plan_channels(
            intent="code_lib",
            tech_stack=["python"],
            depth="D2",
            query="pdf table extraction",
            goal="Extract tables from PDFs",
            configured_mcp=["obsidian"],
            prefs={"disabled_channels": [], "skip_sidecar_prompt": True},
            sidecar_status={"configured": False},
        )
        priv_entries = {x["id"]: x for x in plan_mcp["preflight"]["tier_b_private_consent"]}
        self.assertIn("notes-mcp", priv_entries)
        self.assertEqual(priv_entries["notes-mcp"]["detected_mcp"], ["obsidian"])
        self.assertNotIn("notes-mcp", [x["id"] for x in plan_mcp["preflight"]["ready"]])

        # Multilingual private-asset cue (e.g., bookmarks / 灵感库) and repo .scout/ history detection
        plan_cue = plan_channels(
            intent="code_lib",
            depth="D2",
            tech_stack=[],
            query="search engine",
            goal="先查一下我的灵感库和 bookmarks",
            prefs={"disabled_channels": [], "skip_sidecar_prompt": True},
            sidecar_status={"configured": False},
            has_local_scout_history=True,
        )
        cue_priv_ids = {x["id"] for x in plan_cue["preflight"]["tier_b_private_consent"]}
        self.assertTrue({"private_kb", "history-scout"}.issubset(cue_priv_ids))

        # CLI --repo-path inspects strictly <repo-path>/.scout (empty dir stays silent; non-empty surfaces history-scout)
        import subprocess
        empty_repo = Path(self.tmp.name) / "empty_repo"
        empty_repo.mkdir()
        (empty_repo / ".scout").mkdir()
        prefs_skip = Path(self.tmp.name) / "prefs_skip.json"
        prefs_skip.write_text(json.dumps({"disabled_channels": [], "skip_sidecar_prompt": True}), encoding="utf-8")
        env_cli = dict(os.environ, SCOUT_PREFS_CONFIG=str(prefs_skip), SCOUT_SIDECAR_CONFIG=str(Path(self.tmp.name) / "none.json"))
        scout_py = str(CLI_ROOT / "cli/scout.py")
        r_empty = subprocess.run([sys.executable, scout_py, "plan", "--intent", "code_lib", "--query", "pdf", "--repo-path", str(empty_repo)], capture_output=True, text=True, env=env_cli)
        self.assertEqual(json.loads(r_empty.stdout)["preflight"]["tier_b_private_consent"], [])
        (empty_repo / ".scout" / "old.md").write_text("prior scout", encoding="utf-8")
        r_hist = subprocess.run([sys.executable, scout_py, "plan", "--intent", "code_lib", "--query", "pdf", "--repo-path", str(empty_repo)], capture_output=True, text=True, env=env_cli)
        self.assertEqual([x["id"] for x in json.loads(r_hist.stdout)["preflight"]["tier_b_private_consent"]], ["history-scout"])

        # Preflight reports required recipe keys, respects permanent opt-out & mutex web_search peer
        for k in ("EXA_API_KEY", "TAVILY_API_KEY", "BRAVE_API_KEY", "PRODUCTHUNT_TOKEN"):
            os.environ.pop(k, None)
        pf_req = build_preflight_report(
            target_cli_channels=["gh-evergreen"],
            target_recipe_channels=["tavily", "brave", "product-hunt"],
            depth="D2",
            sidecar_status={"configured": True, "protocol": "typesafe", "model": "jev-latest"},
            prefs=loaded_prefs,
            host_has_search=False,
        )
        self.assertEqual([x["id"] for x in pf_req["tier_a_required"]], ["brave"])
        self.assertEqual(sorted(pf_req["permanently_disabled"]), ["product-hunt", "tavily"])

        pf_mutex = build_preflight_report(
            target_cli_channels=[],
            target_recipe_channels=["tavily", "brave"],
            depth="D2",
            sidecar_status={"configured": True, "protocol": "typesafe", "model": "jev-latest"},
            prefs={"disabled_channels": [], "skip_sidecar_prompt": False},
            host_has_search=True,
        )
        self.assertFalse(pf_mutex["tier_a_required"])
        self.assertEqual(len(pf_mutex["satisfied_by_peer"]), 2)
        self.assertTrue(clear_channel_preferences())

    def test_history_scout_consent_archive_permissions_and_installer_dir_guard(self):
        import subprocess

        # 1. history-scout moves to ready when enable_private=True (no infinite confirmation loop)
        plan_hist_auth = plan_channels(
            intent="code_lib",
            tech_stack=["python"],
            depth="D2",
            query="pdf table",
            goal="Extract tables from PDF",
            enable_private=True,
            has_local_scout_history=True,
            prefs={"disabled_channels": [], "skip_sidecar_prompt": True},
            sidecar_status={"configured": False},
        )
        self.assertEqual(plan_hist_auth["preflight"]["tier_b_private_consent"], [])
        self.assertIn("history-scout", [x["id"] for x in plan_hist_auth["preflight"]["ready"]])
        self.assertFalse(plan_hist_auth["needs_confirmation"])

        # 2. Raw archive defaults to UID-scoped temp dir with 0700 dir / 0600 file permissions & refuses symlinks
        raw_base = get_raw_base_dir()
        if hasattr(os, "getuid"):
            self.assertIn(f"wish-scout-{os.getuid()}", str(raw_base))
        os.environ["SCOUT_RAW_DIR"] = str(Path(self.tmp.name) / "priv_raw")
        arch_path, _ = archive_json("perm_run", "batch", {"secret": "local_code"})
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(Path(arch_path).stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(Path(arch_path).parent.stat().st_mode), 0o700)
            symlink_target = Path(self.tmp.name) / "outside.json"
            symlink_target.write_text("do not overwrite", encoding="utf-8")
            evil_link = Path(arch_path).parent / "evil.json"
            evil_link.symlink_to(symlink_target)
            with self.assertRaises(OSError):
                archive_json("perm_run", "evil", {"x": 1})
            self.assertEqual(symlink_target.read_text(encoding="utf-8"), "do not overwrite")

        # 3. install.sh refuses to nest symlink inside an existing non-symlink directory
        existing_dir = Path(self.tmp.name) / "skills_dir"
        (existing_dir / "wish-scout").mkdir(parents=True)
        r_inst = subprocess.run(
            ["/bin/bash", str(ROOT / "install.sh"), "--target", "custom", "--dir", str(existing_dir)],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(r_inst.returncode, 0)
        self.assertIn("not a symlink", r_inst.stderr)
        self.assertFalse((existing_dir / "wish-scout" / "wish-scout").exists())


if __name__ == "__main__":
    unittest.main()
