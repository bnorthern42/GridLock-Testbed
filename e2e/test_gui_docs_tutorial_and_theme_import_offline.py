#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_docs_tutorial_and_theme_import.py.

Verifies VS Code JSON theme fixture generation (valid and malformed), conversion
to GridLock global theme TOML, and About dialog metadata validation.
"""

from __future__ import annotations

import json
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.test_gui_docs_tutorial_and_theme_import import (  # noqa: E402
    convert_vscode_theme_to_gridlock_toml,
    verify_about_metadata,
    write_sample_vscode_theme,
)


class DocsTutorialAndThemeImportOfflineTests(unittest.TestCase):
    def test_write_sample_vscode_theme_valid_and_malformed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_theme_fix_") as td:
            valid_path = write_sample_vscode_theme(td, valid=True)
            self.assertTrue(valid_path.is_file())
            parsed = json.loads(valid_path.read_text(encoding="utf-8"))
            self.assertIn("name", parsed)
            self.assertIn("colors", parsed)
            self.assertIn("editor.background", parsed["colors"])
            self.assertIn("editor.foreground", parsed["colors"])
            self.assertIsInstance(parsed.get("tokenColors"), list)

            bad_path = write_sample_vscode_theme(td, valid=False)
            self.assertTrue(bad_path.is_file())
            with self.assertRaises(json.JSONDecodeError):
                json.loads(bad_path.read_text(encoding="utf-8"))

            # Verify valid JSON converts cleanly to GridLock <config_dir>/themes/imported_*.toml
            themes_dir = Path(td) / "themes"
            toml_path = convert_vscode_theme_to_gridlock_toml(valid_path, themes_dir)
            self.assertTrue(toml_path.is_file())
            toml_data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
            self.assertTrue(str(toml_data["theme"]["id"]).startswith("imported_"))
            self.assertEqual(toml_data["swatches"]["canvas"], parsed["colors"]["editor.background"])

    def test_verify_about_metadata_checks_name_and_version(self) -> None:
        info = verify_about_metadata("GridLock Workstation v0.18.2\nMIT License\nQt 6.10")
        self.assertEqual(info["app"], "GridLock")
        self.assertEqual(info["version"], "0.18.2")

        info2 = verify_about_metadata("About GridLock\nVersion 1.2.3-rc1\nCopyright 2026")
        self.assertEqual(info2["version"], "1.2.3")

        with self.assertRaises(AssertionError):
            verify_about_metadata("Unknown App v0.18.2")

        with self.assertRaises(AssertionError):
            verify_about_metadata("GridLock Workstation (no version string)")

        with self.assertRaises(AssertionError):
            verify_about_metadata("")


if __name__ == "__main__":
    unittest.main()
