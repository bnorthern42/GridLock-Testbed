#!/usr/bin/env python3
"""Offline unit tests for Build/GDB ANSI colorization and redesigned New Project
wizard helpers (`e2e/build/build_colors_wizard_fixtures.py` and
`e2e/build/test_gui_build_colors_and_wizard.py`, Prompts 721 + 722).
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class TestGuiBuildColorsAndWizardOffline(unittest.TestCase):
    """Offline unit tests verifying 721/722 fixtures and helper contracts."""

    def test_ansi_error_cmake_fixture_and_escape_checker(self) -> None:
        """Fixture writes ANSI-colored CMake error project and detects raw escapes."""
        from e2e.build.build_colors_wizard_fixtures import (
            assert_no_raw_ansi_escapes,
            write_ansi_error_cmake_project,
        )

        with tempfile.TemporaryDirectory(prefix="gl_721_off_") as td:
            ws = Path(td) / "ansi_proj"
            info = write_ansi_error_cmake_project(ws)
            self.assertTrue(info["cmake"].is_file())
            self.assertTrue(info["source"].is_file())
            cmake_txt = info["cmake"].read_text(encoding="utf-8")
            self.assertIn("-fdiagnostics-color=always", cmake_txt)
            src_txt = info["source"].read_text(encoding="utf-8")
            self.assertIn("missing_ansi_symbol", src_txt)

        assert_no_raw_ansi_escapes("bad.c:3:12: error: 'missing_ansi_symbol' undeclared")
        with self.assertRaises(AssertionError):
            assert_no_raw_ansi_escapes("\x1b[1;31merror:\x1b[0m bad.c:3:12")

    def test_wizard_catalog_constants_and_non_empty_collision_fixture(self) -> None:
        """Wizard catalog matches 4 headers + 9 unified types and collision dir."""
        from e2e.build.build_colors_wizard_fixtures import (
            WIZARD_CATEGORY_HEADERS,
            WIZARD_PROJECT_TYPES,
            write_existing_project_collision,
        )

        self.assertEqual(len(WIZARD_CATEGORY_HEADERS), 4)
        self.assertEqual(len(WIZARD_PROJECT_TYPES), 9)
        self.assertIn("HPC / Parallel Application", WIZARD_PROJECT_TYPES)
        self.assertIn("C / C++ Application", WIZARD_PROJECT_TYPES)
        self.assertIn("Rust Application", WIZARD_PROJECT_TYPES)

        with tempfile.TemporaryDirectory(prefix="gl_722_off_") as td:
            base = Path(td)
            coll = write_existing_project_collision(base, "occupied_demo")
            self.assertTrue((coll / "CMakeLists.txt").is_file())

    def test_report_formatter_and_suite_module_import(self) -> None:
        """Report formatter emits clean ASCII and live suite module is importable."""
        from e2e.build.build_colors_wizard_fixtures import format_721_722_report
        import e2e.build.test_gui_build_colors_and_wizard as live_mod

        self.assertTrue(hasattr(live_mod, "TestGuiBuildColorsAndWizardLive"))
        tbl = format_721_722_report(
            [
                {"check": "build_raw_ansi", "status": "PASS", "details": "ON/OFF ok"},
                {"check": "wizard_ux", "status": "PASS", "details": "3-step ok"},
            ]
        )
        self.assertIn("build_raw_ansi", tbl)
        self.assertNotIn("\u2014", tbl)


if __name__ == "__main__":
    unittest.main()
