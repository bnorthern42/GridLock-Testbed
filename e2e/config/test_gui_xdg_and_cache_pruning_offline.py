#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_xdg_and_cache_pruning.py.

Verifies stale cache artifact seeding, XDG state/cache layout auditing, and
real ~/.config leak detection without launching GridLock.
"""

from __future__ import annotations

import os
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.config.test_gui_xdg_and_cache_pruning import (  # noqa: E402
    audit_xdg_layout,
    build_xdg_theme_config_toml,
    detect_real_config_leaks,
    diff_real_config_snapshots,
    find_workstation_conf_files,
    seed_stale_cache_artifacts,
    snapshot_real_config_state,
    verify_cache_pruning,
)


class XdgAndCachePruningOfflineTests(unittest.TestCase):
    def test_build_xdg_theme_config_toml_uses_canonical_schema_v1(self) -> None:
        raw = build_xdg_theme_config_toml("dark_teal")
        self.assertEqual(raw, 'schema_version = 1\n\n[appearance]\ntheme = "dark_teal"\n')
        parsed = tomllib.loads(raw)
        self.assertEqual(parsed.get("schema_version"), 1)
        self.assertNotIn("theme", parsed)
        self.assertEqual(parsed.get("appearance", {}).get("theme"), "dark_teal")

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

    def test_audit_xdg_layout_requires_all_expected_state_and_cache_artifacts(self) -> None:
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

            # Removing gdb_history must fail strict audit
            (state_dir / "gdb_history").unlink()
            self.assertFalse(audit_xdg_layout(state_dir, cache_dir)["ok"])
            (state_dir / "gdb_history").write_text("info registers\n", encoding="utf-8")

            # Removing clangd_xdg must fail strict audit
            (cache_dir / "clangd_xdg").rmdir()
            self.assertFalse(audit_xdg_layout(state_dir, cache_dir)["ok"])
            (cache_dir / "clangd_xdg").mkdir()

            # Removing plugin_cache.json must fail strict audit
            (cache_dir / "plugin_cache.json").unlink()
            self.assertFalse(audit_xdg_layout(state_dir, cache_dir)["ok"])

            # Empty dirs fail core ok check
            empty_report = audit_xdg_layout(Path(td) / "missing_state", Path(td) / "missing_cache")
            self.assertFalse(empty_report["ok"])

    def test_verify_cache_pruning_enforces_strict_qss_and_generated_colorscheme_pruning(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_xdg_prune_") as td:
            cache_dir = Path(td) / "gridlock"
            seeded = seed_stale_cache_artifacts(cache_dir)

            # Unpruned .qss always fails
            res_unpruned_qss = verify_cache_pruning(seeded, cache_dir)
            self.assertFalse(res_unpruned_qss["ok"])
            self.assertEqual(len(res_unpruned_qss["remaining_stale_qss"]), len(seeded["stale_qss"]))

            # Prune stale .qss; with no generated terminal theme, fallback
            # build passes cleanly
            for p in seeded["stale_qss"]:
                p.unlink()
            res_fallback = verify_cache_pruning(seeded, cache_dir)
            self.assertTrue(res_fallback["ok"])
            self.assertFalse(res_fallback["terminal_theme_generated"])
            self.assertEqual(res_fallback["remaining_stale_qss"], [])

            # Once a terminal .colorscheme is generated, leftover stale hash
            # files MUST fail
            generated_cs = cache_dir / "terminal_themes" / "GridLock_dark_teal_11223344.colorscheme"
            generated_cs.write_text("[General]\nDescription=GridLock dark_teal\n", encoding="utf-8")
            res_unpruned_cs = verify_cache_pruning(seeded, cache_dir)
            self.assertTrue(res_unpruned_cs["terminal_theme_generated"])
            self.assertFalse(res_unpruned_cs["ok"])
            self.assertEqual(
                len(res_unpruned_cs["remaining_stale_colorschemes"]),
                len(seeded["stale_colorschemes"]),
            )

            # Removing stale .colorscheme hash files makes pruning check pass
            for p in seeded["stale_colorschemes"]:
                p.unlink()
            res_clean = verify_cache_pruning(seeded, cache_dir)
            self.assertTrue(res_clean["terminal_theme_generated"])
            self.assertEqual(res_clean["generated_colorschemes"], [generated_cs.name])
            self.assertEqual(res_clean["remaining_stale_colorschemes"], [])
            self.assertTrue(res_clean["ok"])

    def test_detect_real_config_leaks_identifies_new_entries_only(self) -> None:
        before = {"gridlock", "kdeglobals", "fontconfig"}
        after_clean = {"gridlock", "kdeglobals", "fontconfig"}
        self.assertEqual(detect_real_config_leaks(before, after_clean), [])

        after_leaked = {"gridlock", "kdeglobals", "fontconfig", "gridlock-e2e-leak", "clangd"}
        self.assertEqual(detect_real_config_leaks(before, after_leaked), ["clangd", "gridlock-e2e-leak"])

    def test_snapshot_and_diff_real_config_detects_nested_gridlock_writes_and_workstation_conf(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_cfg_snap_") as td:
            fake_cfg = Path(td) / "dot_config"
            gl_dir = fake_cfg / "gridlock"
            (gl_dir / "plugins").mkdir(parents=True)
            cfg_file = gl_dir / "config.toml"
            cfg_file.write_text('schema_version = 1\n\n[appearance]\ntheme = "gridlock_slate"\n', encoding="utf-8")

            before = snapshot_real_config_state(fake_cfg)
            self.assertTrue(before["gridlock_dir_exists"])
            self.assertIn("config.toml", before["gridlock_entries"])

            # Identical state reports clean
            after_clean = snapshot_real_config_state(fake_cfg)
            clean_diff = diff_real_config_snapshots(before, after_clean)
            self.assertTrue(clean_diff["ok"])
            self.assertEqual(clean_diff["modified_gridlock_entries"], [])
            self.assertEqual(clean_diff["added_gridlock_entries"], [])
            self.assertEqual(clean_diff["workstation_conf_created"], [])

            # Modifying mtime on an existing file inside ~/.config/gridlock/
            # must fail
            st = cfg_file.stat()
            os.utime(cfg_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            after_mtime = snapshot_real_config_state(fake_cfg)
            mtime_diff = diff_real_config_snapshots(before, after_mtime)
            self.assertFalse(mtime_diff["ok"])
            self.assertIn("config.toml", mtime_diff["modified_gridlock_entries"])

            # Creating workstation.conf inside ~/.config/gridlock/ must be
            # flagged explicitly
            ws_conf = gl_dir / "workstation.conf"
            ws_conf.write_text("[General]\nlegacy=true\n", encoding="utf-8")
            after_ws = snapshot_real_config_state(fake_cfg)
            ws_diff = diff_real_config_snapshots(before, after_ws)
            self.assertFalse(ws_diff["ok"])
            self.assertIn("gridlock/workstation.conf", ws_diff["workstation_conf_created"])
            self.assertIn("workstation.conf", ws_diff["added_gridlock_entries"])

            # Standalone workstation.conf finder detects nested legacy files too
            found_ws = find_workstation_conf_files(fake_cfg)
            self.assertEqual(len(found_ws), 1)
            self.assertTrue(found_ws[0].endswith("workstation.conf"))


if __name__ == "__main__":
    unittest.main()
