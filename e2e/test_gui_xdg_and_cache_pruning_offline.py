#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_xdg_and_cache_pruning.py.

Verifies stale cache artifact seeding, XDG state/cache layout auditing, and
real ~/.config leak detection without launching GridLock.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_xdg_and_cache_pruning import (  # noqa: E402
    audit_xdg_layout,
    detect_real_config_leaks,
    seed_stale_cache_artifacts,
)


class XdgAndCachePruningOfflineTests(unittest.TestCase):
    def test_seed_stale_cache_artifacts_creates_qss_and_colorscheme_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_xdg_seed_") as td:
            cache_dir = Path(td) / "gridlock"
            seeded = seed_stale_cache_artifacts(cache_dir)
            self.assertGreaterEqual(len(seeded["stale_qss"]), 2)
            self.assertGreaterEqual(len(seeded["stale_colorschemes"]), 2)
            for p in seeded["stale_qss"]:
                self.assertTrue(Path(p).is_file())
                self.assertTrue(str(p).endswith(".qss"))
            for p in seeded["stale_colorschemes"]:
                self.assertTrue(Path(p).is_file())
                self.assertTrue(str(p).endswith(".colorscheme"))

    def test_audit_xdg_layout_detects_state_and_cache_artifacts(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_xdg_audit_") as td:
            state_dir = Path(td) / "state" / "gridlock"
            cache_dir = Path(td) / "cache" / "gridlock"
            state_dir.mkdir(parents=True)
            (cache_dir / "acss").mkdir(parents=True)
            (cache_dir / "terminal_themes").mkdir(parents=True)
            (cache_dir / "clangd_xdg").mkdir(parents=True)
            (state_dir / "state.toml").write_text("schema_version = 1\n", encoding="utf-8")
            (state_dir / "gdb_history").write_text("info registers\n", encoding="utf-8")
            (cache_dir / "plugin_cache.json").write_text("{}\n", encoding="utf-8")

            report = audit_xdg_layout(state_dir, cache_dir)
            self.assertTrue(report["state_dir_exists"])
            self.assertTrue(report["cache_dir_exists"])
            self.assertTrue(report["has_state_toml"])
            self.assertTrue(report["has_gdb_history"])
            self.assertTrue(report["has_acss_dir"])
            self.assertTrue(report["has_terminal_themes_dir"])
            self.assertTrue(report["has_clangd_xdg_dir"])
            self.assertTrue(report["has_plugin_cache"])
            self.assertTrue(report["ok"])

            # Empty dirs fail core ok check
            empty_report = audit_xdg_layout(Path(td) / "missing_state", Path(td) / "missing_cache")
            self.assertFalse(empty_report["ok"])

    def test_detect_real_config_leaks_identifies_new_entries_only(self) -> None:
        before = {"gridlock", "kdeglobals", "fontconfig"}
        after_clean = {"gridlock", "kdeglobals", "fontconfig"}
        self.assertEqual(detect_real_config_leaks(before, after_clean), [])

        after_leaked = {"gridlock", "kdeglobals", "fontconfig", "gridlock-e2e-leak", "clangd"}
        self.assertEqual(detect_real_config_leaks(before, after_leaked), ["clangd", "gridlock-e2e-leak"])


if __name__ == "__main__":
    unittest.main()
