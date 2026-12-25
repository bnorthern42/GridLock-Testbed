"""Offline unit tests for e2e/test_gui_workspace_trust.py (no display or GridLock binary required)."""

from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path

from e2e.test_gui_workspace_trust import (
    build_precedence_env,
    format_trust_report,
    verify_untrusted_blocked,
    write_trust_config,
)


class TestGuiWorkspaceTrustOffline(unittest.TestCase):
    """Verify precedence env builder, untrusted sentinel checker, trust TOML writer, and summary report."""

    def test_build_precedence_env_sets_and_clears_config_vars_cleanly(self) -> None:
        base = {
            "PATH": "/usr/bin",
            "GRIDLOCK_CONFIG_DIR": "/stale/a",
            "GRIDLOCK_TEST_CONFIG_DIR": "/stale/b",
        }
        env_both = build_precedence_env(base, gridlock_cfg="/tmp/g_cfg", test_cfg="/tmp/t_cfg")
        self.assertEqual(env_both["GRIDLOCK_CONFIG_DIR"], "/tmp/g_cfg")
        self.assertEqual(env_both["GRIDLOCK_TEST_CONFIG_DIR"], "/tmp/t_cfg")
        # Original dict must not be mutated
        self.assertEqual(base["GRIDLOCK_CONFIG_DIR"], "/stale/a")

        env_only_test = build_precedence_env(base, gridlock_cfg=None, test_cfg="/tmp/t_only")
        self.assertNotIn("GRIDLOCK_CONFIG_DIR", env_only_test)
        self.assertEqual(env_only_test["GRIDLOCK_TEST_CONFIG_DIR"], "/tmp/t_only")

        env_none = build_precedence_env(base, gridlock_cfg=None, test_cfg=None)
        self.assertNotIn("GRIDLOCK_CONFIG_DIR", env_none)
        self.assertNotIn("GRIDLOCK_TEST_CONFIG_DIR", env_none)

    def test_verify_untrusted_blocked_checks_sentinel_absence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = Path(tmp) / "untrusted_ran.sentinel"
            ok_res = verify_untrusted_blocked(sentinel)
            self.assertTrue(ok_res["blocked"])
            self.assertFalse(ok_res["sentinel_exists"])

            sentinel.write_text("executed\n", encoding="utf-8")
            bad_res = verify_untrusted_blocked(sentinel)
            self.assertFalse(bad_res["blocked"])
            self.assertTrue(bad_res["sentinel_exists"])

    def test_write_trust_config_emits_valid_toml_with_workspaces_and_binaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "cfg"
            fake_sha = "a" * 64
            cfg_path = write_trust_config(
                cfg_dir,
                trusted_workspaces=["/tmp/ws_allowed"],
                trusted_binaries={"/tmp/ws_allowed/.gridlock/plugins/probe.so": fake_sha},
                extra_ui={"search_popup_size": "small"},
            )
            parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["plugins"]["trusted_workspaces"], ["/tmp/ws_allowed"])
            self.assertEqual(
                parsed["plugins"]["trusted_workspace_binaries"]["/tmp/ws_allowed/.gridlock/plugins/probe.so"],
                fake_sha,
            )
            self.assertEqual(parsed["ui"]["search_popup_size"], "small")

    def test_format_trust_report_renders_table(self) -> None:
        table = format_trust_report(
            [
                {"check": "Untrusted .so Blocked", "details": "ELF ctor blocked; 0 sentinel", "status": "PASS"},
                {"check": "Precedence --config-dir > ENV", "details": "small won over xlarge", "status": "PASS"},
            ]
        )
        self.assertIn("Untrusted .so Blocked", table)
        self.assertIn("Precedence --config-dir > ENV", table)
        self.assertIn("PASS", table)


if __name__ == "__main__":
    unittest.main()
