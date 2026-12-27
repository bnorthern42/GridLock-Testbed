"""Offline unit tests for e2e/test_gui_workspace_trust.py (no display or GridLock
binary required).
"""

from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path

from e2e.plugins.test_gui_workspace_trust import (
    audit_global_config_no_program_args,
    build_oversized_toml_payload,
    build_precedence_env,
    compute_file_sha256,
    format_trust_report,
    read_trusted_workspaces,
    validate_trust_dialog_content,
    verify_untrusted_blocked,
    write_trust_config,
)


class TestGuiWorkspaceTrustOffline(unittest.TestCase):
    """Verify precedence env builder, untrusted sentinel checker, trust TOML
    writer, and summary report.
    """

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

    def test_compute_file_sha256_returns_lowercase_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "init.lua"
            p.write_text("return true\n", encoding="utf-8")
            digest = compute_file_sha256(p)
            self.assertEqual(len(digest), 64)
            self.assertEqual(digest, digest.lower())
            self.assertEqual(digest, compute_file_sha256(p))

    def test_build_oversized_toml_payload_exceeds_4mib_and_parses_valid_toml(self) -> None:
        payload = build_oversized_toml_payload(sentinel_popup_size="xlarge")
        raw_bytes = payload.encode("utf-8")
        self.assertGreater(len(raw_bytes), 4 * 1024 * 1024)
        parsed = tomllib.loads(payload)
        self.assertEqual(parsed["schema_version"], 1)
        self.assertEqual(parsed["ui"]["search_popup_size"], "xlarge")

    def test_audit_global_config_no_program_args_detects_leaks_and_passes_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "cfg"
            cfg.mkdir(parents=True, exist_ok=True)
            (cfg / "config.toml").write_text(
                'schema_version = 1\n\n[ui]\nsearch_popup_size = "small"\n',
                encoding="utf-8",
            )
            clean_res = audit_global_config_no_program_args(cfg, "NO_GLOBAL_LEAK_74")
            self.assertTrue(clean_res["clean"], f"Expected clean global config: {clean_res}")
            self.assertEqual(clean_res["violations"], [])

            # Injecting a forbidden programArgs key or sentinel must fail the
            # audit.
            (cfg / "config.toml").write_text(
                'schema_version = 1\n\n[project]\nprogramArgs = "--arg=NO_GLOBAL_LEAK_74"\n',
                encoding="utf-8",
            )
            dirty_res = audit_global_config_no_program_args(cfg, "NO_GLOBAL_LEAK_74")
            self.assertFalse(dirty_res["clean"])
            self.assertGreaterEqual(len(dirty_res["violations"]), 1)

            # Also catches sentinel leaking into debugger.conf.
            (cfg / "config.toml").write_text("schema_version = 1\n", encoding="utf-8")
            (cfg / "debugger.conf").write_text(
                "[project]\ntargetArguments=--arg=NO_GLOBAL_LEAK_74\n",
                encoding="utf-8",
            )
            ini_dirty = audit_global_config_no_program_args(cfg, "NO_GLOBAL_LEAK_74")
            self.assertFalse(ini_dirty["clean"])
            self.assertTrue(any("debugger.conf" in v for v in ini_dirty["violations"]))

    def test_read_trusted_workspaces_and_validate_trust_dialog_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "cfg"
            self.assertEqual(read_trusted_workspaces(cfg), [])
            ws = "/tmp/e2e_demo_workspace"
            write_trust_config(cfg, trusted_workspaces=[ws])
            self.assertEqual(read_trusted_workspaces(cfg), [ws])

            valid_texts = [
                f"Do you trust the workspace at:\n{ws}",
                "Enables LSP servers, external code formatters, and .gdbinit / .lldbinit scripts.",
            ]
            validate_trust_dialog_content(valid_texts, ws, expect_capabilities=True)
            validate_trust_dialog_content(
                [f"Workspace is currently trusted:\n{ws}"],
                ws,
                expect_capabilities=False,
            )

            with self.assertRaises(AssertionError):
                validate_trust_dialog_content(["Missing path"], ws, expect_capabilities=False)

            with self.assertRaises(AssertionError):
                validate_trust_dialog_content([f"Trust {ws}?"], ws, expect_capabilities=True)


if __name__ == "__main__":
    unittest.main()
