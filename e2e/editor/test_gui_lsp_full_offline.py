"""Offline unit tests for e2e/test_gui_lsp_full.py (no display or GridLock binary
required).
"""

from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path

import e2e.editor.test_gui_lsp_full as lsp_mod
from e2e.editor.test_gui_lsp_full import (
    detect_lsp_servers,
    format_lsp_report,
    LSP_SERVER_BINARIES,
    verify_rename_applied,
    write_lsp_config,
)


class TestGuiLspFullOffline(unittest.TestCase):
    """Verify LSP server detection, rename checker, TOML config builder, and
    summary table.
    """

    def test_detect_lsp_servers_reports_all_four_servers(self) -> None:
        fake_bins = {
            "clangd": "/usr/bin/clangd",
            "rust-analyzer": None,
            "zls": "/usr/local/bin/zls",
            "ols": None,
        }
        status = detect_lsp_servers(which_fn=lambda name: fake_bins.get(name))
        self.assertEqual(set(status.keys()), set(LSP_SERVER_BINARIES))
        self.assertEqual(status["clangd"], "/usr/bin/clangd")
        self.assertIsNone(status["rust-analyzer"])
        self.assertEqual(status["zls"], "/usr/local/bin/zls")
        self.assertIsNone(status["ols"])

    def test_verify_rename_applied_checks_full_rename_without_strays(self) -> None:
        before = (
            "int compute_alpha(int v) { return v + 1; }\n"
            "int main(void) { return compute_alpha(5); }\n"
        )
        good_after = (
            "int compute_beta(int v) { return v + 1; }\n"
            "int main(void) { return compute_beta(5); }\n"
        )
        partial_after = (
            "int compute_beta(int v) { return v + 1; }\n"
            "int main(void) { return compute_alpha(5); }\n"
        )
        ok_res = verify_rename_applied(before, good_after, "compute_alpha", "compute_beta")
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["old_remaining"], 0)
        self.assertEqual(ok_res["new_count"], 2)

        bad_res = verify_rename_applied(before, partial_after, "compute_alpha", "compute_beta")
        self.assertFalse(bad_res["ok"])
        self.assertEqual(bad_res["old_remaining"], 1)
        self.assertEqual(bad_res["new_count"], 1)

    def test_write_lsp_config_emits_canonical_editor_completion_toml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = write_lsp_config(
                Path(tmp) / "config.toml",
                completion_preview_mode="always",
                min_chars=5,
                format_on_save=True,
                lsp_bin_override="/nonexistent/clangd-missing",
            )
            parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["schema_version"], 1)
            self.assertEqual(parsed["editor"]["format_on_save"], True)
            self.assertEqual(parsed["editor"]["completion"]["preview_mode"], "always")
            self.assertEqual(parsed["editor"]["completion"]["min_chars"], 5)
            self.assertNotIn("completion_preview_mode", parsed["editor"])
            self.assertNotIn("lsp_completion_min_chars", parsed["editor"])
            self.assertEqual(parsed["lsp"]["clangd_path"], "/nonexistent/clangd-missing")

            cfg_default = write_lsp_config(
                Path(tmp),
                completion_preview_mode="hover_only",
                min_chars=3,
                format_on_save=False,
                lsp_bin_override=None,
            )
            parsed_def = tomllib.loads(cfg_default.read_text(encoding="utf-8"))
            self.assertEqual(parsed_def["editor"]["completion"]["preview_mode"], "hover_only")
            self.assertEqual(parsed_def["editor"]["completion"]["min_chars"], 3)
            self.assertEqual(parsed_def["editor"]["format_on_save"], False)
            self.assertNotIn("completion_preview_mode", parsed_def["editor"])
            self.assertNotIn("lsp_completion_min_chars", parsed_def["editor"])
            self.assertEqual(parsed_def["lsp"]["clangd_path"], "clangd")

    def test_dead_go_to_line_helper_removed(self) -> None:
        self.assertFalse(
            hasattr(lsp_mod, "_go_to_line"),
            "Dead _go_to_line helper should be removed from e2e/test_gui_lsp_full.py",
        )

    def test_format_lsp_report_renders_table(self) -> None:
        table = format_lsp_report(
            [
                {"feature": "Autocomplete", "server": "clangd", "details": "popup accepted", "status": "PASS"},
                {"feature": "Optional LSP", "server": "rust-analyzer", "details": "binary not installed", "status": "SKIP"},
            ]
        )
        self.assertIn("Autocomplete", table)
        self.assertIn("rust-analyzer", table)
        self.assertIn("SKIP", table)


if __name__ == "__main__":
    unittest.main()
