"""Offline unit tests for e2e/test_gui_config_autoreload.py (no live display
required).
"""

from __future__ import annotations

import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
    build_extended_config_toml,
    build_hot_reload_test_toml,
    find_config_actions,
    parse_restart_required_status,
    verify_config_file_seeded,
    verify_hot_reload_ui_state,
)


class TestGuiConfigAutoreloadOffline(unittest.TestCase):
    """Covers atomic TOML writing, config action matching across UI entry points,
    and template seed checks.
    """

    def test_atomic_write_text_replaces_inode_and_leaves_no_temp_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-atomic-write-") as tmp:
            root = Path(tmp)
            target = root / "config.toml"
            atomic_write_text(target, 'schema_version = 1\n[editor]\ntab_width = 4\n')
            self.assertTrue(target.is_file())
            self.assertIn("tab_width = 4", target.read_text(encoding="utf-8"))
            ino1 = target.stat().st_ino

            atomic_write_text(target, 'schema_version = 1\n[editor]\ntab_width = 2\n')
            self.assertIn("tab_width = 2", target.read_text(encoding="utf-8"))
            ino2 = target.stat().st_ino
            self.assertNotEqual(ino1, ino2, "Expected atomic os.replace to replace the target inode")
            # Ensure no leftover sibling temp files remain
            self.assertEqual([p.name for p in root.iterdir()], ["config.toml"])

    def test_find_config_actions_matches_global_and_workspace_across_ui_surfaces(self) -> None:
        file_items = [
            "Open Workspace...",
            "Project Settings...",
            "Open Global Config (config.toml)",
            "Open Workspace Config",
            "Exit",
        ]
        f_res = find_config_actions(file_items)
        self.assertEqual(f_res["global"], ["Open Global Config (config.toml)"])
        self.assertEqual(f_res["workspace"], ["Open Workspace Config"])
        self.assertEqual(len(f_res["all"]), 2)

        palette_items = [
            "File: Open Global Config (config.toml)",
            "File: Open Workspace Config",
            "Debug: Run / Debug Configurations...",
            "VCS: Config & Aliases...",
        ]
        p_res = find_config_actions(palette_items)
        self.assertEqual(p_res["global"], ["File: Open Global Config (config.toml)"])
        self.assertEqual(p_res["workspace"], ["File: Open Workspace Config"])

        pref_buttons = ["OK", "Cancel", "Apply", "Open Global Config File (config.toml)"]
        pr_res = find_config_actions(pref_buttons)
        self.assertEqual(pr_res["global"], ["Open Global Config File (config.toml)"])
        self.assertEqual(pr_res["workspace"], [])

        absent = find_config_actions(["File: Exit", "Edit: Undo", "VCS: Config & Aliases..."])
        self.assertEqual(absent["all"], [])

    def test_verify_config_file_seeded_checks_existence_and_toml_template(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-seed-chk-") as tmp:
            root = Path(tmp)
            missing = root / "missing.toml"
            empty = root / "empty.toml"
            blank = root / "blank.toml"
            valid_keyval = root / "config.toml"
            valid_comment = root / "workspace.toml"

            empty.write_text("", encoding="utf-8")
            blank.write_text("   \n\t\n", encoding="utf-8")
            valid_keyval.write_text('schema_version = 1\n[appearance]\ncolor_scheme_mode = "auto"\n', encoding="utf-8")
            valid_comment.write_text("# GridLock workspace configuration\n# [appearance]\n", encoding="utf-8")

            self.assertFalse(verify_config_file_seeded(missing))
            self.assertFalse(verify_config_file_seeded(empty))
            self.assertFalse(verify_config_file_seeded(blank))
            self.assertTrue(verify_config_file_seeded(valid_keyval))
            self.assertTrue(verify_config_file_seeded(valid_comment))

    def test_build_hot_reload_test_toml_emits_all_six_reloadable_sections(self) -> None:
        toml_text = build_hot_reload_test_toml(
            theme="solarized_light",
            reduced_motion=True,
            relative_line_numbers=True,
            edge_column=104,
            toolbar_layout=["target_selector", "build", "run", "perspective_toggles"],
            treesitter_enabled=False,
            treesitter_highlight=False,
            treesitter_max_kb=256,
        )
        self.assertIn('[appearance]', toml_text)
        self.assertIn('theme = "solarized_light"', toml_text)
        self.assertIn("reduced_motion = true", toml_text)
        self.assertIn("[editor.gutter]", toml_text)
        self.assertIn("relative_line_numbers = true", toml_text)
        self.assertIn("[editor.guides]", toml_text)
        self.assertIn("edge_column = 104", toml_text)
        self.assertIn("[toolbar]", toml_text)
        self.assertIn('"perspective_toggles"', toml_text)
        self.assertIn("[treesitter]", toml_text)
        self.assertIn("enabled = false", toml_text)
        self.assertIn("max_file_size_kb = 256", toml_text)

    def test_verify_hot_reload_ui_state_validates_all_six_side_effects(self) -> None:
        observed_ok = {
            "rank_spin_showing": False,
            "theme_qss_applied": True,
            "reduced_motion_checked": True,
            "relative_line_numbers_checked": True,
            "edge_column_value": 104,
            "treesitter_enabled_checked": False,
            "treesitter_highlight_checked": False,
            "treesitter_max_kb_value": 256,
        }
        expected = dict(observed_ok)
        ok, mismatches = verify_hot_reload_ui_state(observed_ok, expected)
        self.assertTrue(ok, mismatches)
        self.assertEqual(mismatches, [])

        observed_bad = dict(observed_ok)
        observed_bad["edge_column_value"] = 80
        observed_bad["rank_spin_showing"] = True
        ok_bad, mismatches_bad = verify_hot_reload_ui_state(observed_bad, expected)
        self.assertFalse(ok_bad)
        self.assertEqual(len(mismatches_bad), 2)

    def test_build_extended_config_toml_and_parse_restart_required_status(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_ext_cfg_off_") as td:
            toml_text = build_extended_config_toml(
                Path(td),
                gdb_path="/usr/bin/gdb",
                clangd_path="/usr/bin/clangd",
                disabled_ids=("org.example.probe",),
            )
            parsed = tomllib.loads(toml_text)
            self.assertEqual(parsed["toolbar"]["execution_button_size"], "large")
            self.assertTrue(parsed["toolbar"]["show_execution_button_labels"])
            self.assertEqual(parsed["appearance"]["memory_map_color_scheme"], "Warm")
            self.assertEqual(parsed["debugger"]["default_ranks"], 4)
            self.assertEqual(parsed["debugger"]["gdb_path"], "/usr/bin/gdb")
            self.assertEqual(parsed["terminal"]["font_size"], 12)
            self.assertEqual(parsed["logging"]["terminal_log_level"], "info")
            self.assertEqual(len(parsed["editor"]["inlay_hints"]), 5)
            self.assertEqual(len(parsed["caliper"]), 4)
            self.assertIn("workspaces", parsed["plugins"])

        keys = parse_restart_required_status(
            [
                "ARCH: x86_64",
                "Reloaded config.toml (restart required for: debugger.gdb_path, lsp.clangd_path)",
            ]
        )
        self.assertEqual(keys, ["debugger.gdb_path", "lsp.clangd_path"])
        self.assertEqual(parse_restart_required_status(["Reloaded config.toml"]), [])


if __name__ == "__main__":
    unittest.main()
