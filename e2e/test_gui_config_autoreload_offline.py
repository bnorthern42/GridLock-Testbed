"""Offline unit tests for e2e/test_gui_config_autoreload.py (no live display required)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
    find_config_actions,
    verify_config_file_seeded,
)


class TestGuiConfigAutoreloadOffline(unittest.TestCase):
    """Covers atomic TOML writing, config action matching across UI entry points, and template seed checks."""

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


if __name__ == "__main__":
    unittest.main()
