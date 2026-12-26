#!/usr/bin/env python3
"""Offline unit tests for e2e/test_gui_build_systems_and_wizard.py helpers."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from e2e.build.test_gui_build_systems_and_wizard import (
    detect_build_tools,
    expected_profile_flag_tokens,
    format_build_wizard_report,
    write_cmake_project,
    write_meson_project,
    write_single_file_c_and_asm,
)


class TestGuiBuildSystemsAndWizardOffline(unittest.TestCase):
    """Verify disposable project generators, tool detection, and profile contracts
    without launching GUI.
    """

    def test_write_meson_project_creates_valid_tree(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_meson_off_") as td:
            proj = write_meson_project(td)
            self.assertTrue(proj["meson_build"].is_file())
            self.assertTrue(proj["main_c"].is_file())
            meson_txt = proj["meson_build"].read_text(encoding="utf-8")
            self.assertIn("project(", meson_txt)
            self.assertIn("executable(", meson_txt)
            self.assertIn("meson_demo", meson_txt)
            c_txt = proj["main_c"].read_text(encoding="utf-8")
            self.assertIn("int main(", c_txt)

    def test_write_cmake_project_creates_valid_tree(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_cmake_off_") as td:
            proj = write_cmake_project(td)
            self.assertTrue(proj["cmakelists"].is_file())
            self.assertTrue(proj["main_c"].is_file())
            cmake_txt = proj["cmakelists"].read_text(encoding="utf-8")
            self.assertIn("cmake_minimum_required", cmake_txt)
            self.assertIn("add_executable(cmake_demo", cmake_txt)
            c_txt = proj["main_c"].read_text(encoding="utf-8")
            self.assertIn("int main(", c_txt)

    def test_write_single_file_c_and_asm_creates_standalone_sources(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_single_off_") as td:
            files = write_single_file_c_and_asm(td)
            self.assertTrue(files["c_src"].is_file())
            self.assertTrue(files["asm_src"].is_file())
            self.assertEqual(files["c_src"].suffix, ".c")
            self.assertEqual(files["asm_src"].suffix, ".s")
            c_txt = files["c_src"].read_text(encoding="utf-8")
            asm_txt = files["asm_src"].read_text(encoding="utf-8")
            self.assertIn("int main(", c_txt)
            self.assertIn("_start", asm_txt)
            self.assertNotIn("main:", asm_txt)
            self.assertFalse((Path(td) / "CMakeLists.txt").exists())
            self.assertFalse((Path(td) / "meson.build").exists())
            self.assertFalse((Path(td) / "Makefile").exists())

    def test_detect_build_tools_reports_availability_from_which_fn(self) -> None:
        full = detect_build_tools(lambda name: f"/usr/bin/{name}")
        self.assertEqual(
            full,
            {"cmake": True, "meson": True, "ninja": True, "gcc": True},
        )
        no_meson = detect_build_tools(lambda name: None if name in ("meson", "ninja") else f"/usr/bin/{name}")
        self.assertTrue(no_meson["cmake"])
        self.assertTrue(no_meson["gcc"])
        self.assertFalse(no_meson["meson"])
        self.assertFalse(no_meson["ninja"])

        cc_fallback = detect_build_tools(lambda name: "/usr/bin/cc" if name == "cc" else None)
        self.assertTrue(cc_fallback["gcc"])
        self.assertFalse(cc_fallback["cmake"])

    def test_profile_flag_tokens_and_report_formatter(self) -> None:
        self.assertIn("-g", expected_profile_flag_tokens("Debug"))
        self.assertIn("-O0", expected_profile_flag_tokens("Debug"))
        self.assertIn("-O3", expected_profile_flag_tokens("Release"))
        self.assertIn("-DNDEBUG", expected_profile_flag_tokens("Release"))
        self.assertIn("-fsanitize=address,undefined", expected_profile_flag_tokens("Sanitizers"))
        self.assertIn("-ffpe-trap=invalid,zero,overflow", expected_profile_flag_tokens("FP-Trap"))

        report = format_build_wizard_report(
            [
                {"check": "meson_lifecycle", "details": "build/clean/reconfigure ok", "status": "PASS"},
                {"check": "cmake_lifecycle", "details": "clean/rebuild/reconfigure ok", "status": "PASS"},
            ]
        )
        self.assertIn("meson_lifecycle", report)
        self.assertIn("cmake_lifecycle", report)
        self.assertIn("PASS", report)


if __name__ == "__main__":
    unittest.main()
