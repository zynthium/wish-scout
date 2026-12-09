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

        # Plan surfaces borderline hesitation zone for ai_agent; D1 skips sidecar blocker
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
        self.assertFalse(plan["preflight"]["tier_a_required"])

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


if __name__ == "__main__":
    unittest.main()
