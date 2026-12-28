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
    MAIN_BUILD_FILE_SPECS,
    parse_opened_project_status,
    verify_no_untrusted_probe_sentinels,
    write_cmake_project,
    write_main_build_file_fixtures,
    write_meson_project,
    write_single_file_c_and_asm,
    write_tool_probe_sentinel_bin,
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

    def test_write_main_build_file_fixtures_covers_all_eight_providers(self) -> None:
        """T-066: Fixture generator creates all 8 main build files in distinct dirs."""
        expected_files = (
            ("CMakeLists.txt", "CMake"),
            ("meson.build", "Meson"),
            ("BUILD.bazel", "Bazel"),
            ("Makefile", "Make"),
            ("Cargo.toml", "Cargo"),
            ("fpm.toml", "FPM"),
            ("build.zig", "Zig"),
            ("xmake.lua", "Xmake"),
        )
        self.assertEqual(
            [(s["filename"], s["provider"]) for s in MAIN_BUILD_FILE_SPECS],
            list(expected_files),
        )
        with tempfile.TemporaryDirectory(prefix="gl_mbf_off_") as td:
            root = Path(td)
            fixtures = write_main_build_file_fixtures(root)
            self.assertEqual(len(fixtures), 8)
            seen_dirs: set[Path] = set()
            for spec, entry in zip(MAIN_BUILD_FILE_SPECS, fixtures):
                ws_dir = entry["workspace"]
                bf_path = entry["build_file"]
                marker_path = entry["marker_file"]
                self.assertEqual(entry["filename"], spec["filename"])
                self.assertEqual(entry["provider"], spec["provider"])
                self.assertTrue(ws_dir.is_dir())
                self.assertNotIn(ws_dir, seen_dirs)
                seen_dirs.add(ws_dir)
                self.assertEqual(bf_path.name, spec["filename"])
                self.assertTrue(bf_path.is_file())
                self.assertEqual(bf_path.parent, ws_dir)
                self.assertTrue(marker_path.is_file())
            make_entry = next(e for e in fixtures if e["filename"] == "Makefile")
            self.assertIn("make_sentinel", make_entry)
            self.assertFalse(make_entry["make_sentinel"].exists())
            self.assertIn("$(shell", make_entry["build_file"].read_text(encoding="utf-8"))

    def test_tool_probe_sentinel_bin_and_status_parser(self) -> None:
        """T-066: Sentinel PATH wrappers, verifier, and status parser behave cleanly."""
        with tempfile.TemporaryDirectory(prefix="gl_probe_off_") as td:
            root = Path(td)
            bin_dir = root / "probe_bin"
            sentinel_dir = root / "sentinels"
            make_sentinel = root / "make_sentinel.txt"
            created = write_tool_probe_sentinel_bin(bin_dir, sentinel_dir)
            self.assertEqual(created, bin_dir.resolve())
            for tool in ("cmake", "meson", "bazel", "make", "cargo", "fpm", "zig", "xmake"):
                self.assertTrue((bin_dir / tool).is_file())

            verify_no_untrusted_probe_sentinels(sentinel_dir, make_sentinel)
            (sentinel_dir / "make.ran").write_text("PROBED\n", encoding="utf-8")
            with self.assertRaises(AssertionError):
                verify_no_untrusted_probe_sentinels(sentinel_dir, make_sentinel)
            (sentinel_dir / "make.ran").unlink()
            make_sentinel.write_text("RAN\n", encoding="utf-8")
            with self.assertRaises(AssertionError):
                verify_no_untrusted_probe_sentinels(sentinel_dir, make_sentinel)

        self.assertEqual(
            parse_opened_project_status(["Ready", "Opened project 'ws_cmake' (CMake)"]),
            ("ws_cmake", "CMake"),
        )
        self.assertEqual(
            parse_opened_project_status(["Opened project 'ws_bazel' (Bazel)"]),
            ("ws_bazel", "Bazel"),
        )
        self.assertIsNone(parse_opened_project_status(["Ready", "No project message"]))


if __name__ == "__main__":
    unittest.main()
