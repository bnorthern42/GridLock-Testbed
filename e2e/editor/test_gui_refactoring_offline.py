"""Offline unit tests for e2e/test_gui_refactoring.py (no live display required)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.editor.test_gui_refactoring import (  # noqa: E402
    detect_polyglot_toolchains,
    format_refactor_summary_table,
    POLYGLOT_TOOLCHAINS,
    verify_comment_toggle_roundtrip,
    verify_refactor_diff_preview,
    write_polyglot_refactor_fixtures,
)


class TestGuiRefactoringOffline(unittest.TestCase):
    """Validates polyglot refactoring fixtures, comment roundtrip invariants, and
    toolchain detection.
    """

    def test_write_polyglot_refactor_fixtures_creates_all_expected_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-refactor-off-") as tmp:
            fixtures = write_polyglot_refactor_fixtures(tmp)
            required_keys = {
                "c_header",
                "c_source",
                "cpp_header",
                "cpp_source",
                "flux_header",
                "flux_source",
                "asm_x86_64",
                "asm_aarch64",
                "asm_nasm",
                "odin",
                "rust",
                "zig",
                "fortran",
            }
            self.assertTrue(required_keys.issubset(set(fixtures.keys())))
            for key in required_keys:
                path = fixtures[key]
                self.assertTrue(path.is_file(), f"Missing fixture file for {key}: {path}")
                content = path.read_text(encoding="utf-8")
                self.assertGreater(len(content.strip()), 20, f"Fixture {key} is unexpectedly short")

            # Verify paired C and C++ header/source share stem for
            # HeaderSourceMover
            self.assertEqual(fixtures["c_header"].stem, fixtures["c_source"].stem)
            self.assertEqual(fixtures["c_header"].suffix, ".h")
            self.assertEqual(fixtures["c_source"].suffix, ".c")
            self.assertEqual(fixtures["cpp_header"].stem, fixtures["cpp_source"].stem)
            self.assertEqual(fixtures["cpp_header"].suffix, ".hpp")
            self.assertEqual(fixtures["cpp_source"].suffix, ".cpp")
            self.assertEqual(fixtures["flux_header"].suffix, ".hpp")
            self.assertEqual(fixtures["flux_source"].suffix, ".cpp")
            self.assertEqual(fixtures["asm_x86_64"].suffix, ".s")
            self.assertEqual(fixtures["asm_aarch64"].suffix, ".s")
            self.assertEqual(fixtures["asm_nasm"].suffix, ".nasm")
            self.assertEqual(fixtures["odin"].suffix, ".odin")
            self.assertEqual(fixtures["rust"].suffix, ".rs")
            self.assertEqual(fixtures["zig"].suffix, ".zig")
            self.assertEqual(fixtures["fortran"].suffix, ".f90")

            # Ensure C++ class fixture has member fields and an inline method
            # to move
            hpp_text = fixtures["cpp_header"].read_text(encoding="utf-8")
            self.assertIn("class ParticleState", hpp_text)
            self.assertIn("double kinetic_energy() const", hpp_text)

    def test_verify_comment_toggle_roundtrip_accepts_exact_prefixes_and_rejects_drift(self) -> None:
        # C++ / Rust / Zig / Odin style '//' preserving leading indentation
        orig_cpp = "    int x = 42;\n"
        comm_cpp = "    // int x = 42;\n"
        self.assertTrue(verify_comment_toggle_roundtrip(orig_cpp, comm_cpp, orig_cpp, "//"))

        # Multi-line file where only one target line is toggled
        orig_f90 = "program demo\n  integer :: n\n  n = 7\nend program demo\n"
        comm_f90 = "program demo\n  integer :: n\n  ! n = 7\nend program demo\n"
        self.assertTrue(verify_comment_toggle_roundtrip(orig_f90, comm_f90, orig_f90, "!"))

        # Assembly '#' and ';' prefixes (with or without space after prefix)
        orig_asm = "    movq %rdi, %rax\n"
        self.assertTrue(verify_comment_toggle_roundtrip(orig_asm, "    # movq %rdi, %rax\n", orig_asm, "#"))
        self.assertTrue(verify_comment_toggle_roundtrip(orig_asm, "    #movq %rdi, %rax\n", orig_asm, "#"))
        self.assertTrue(verify_comment_toggle_roundtrip(orig_asm, "    ; movq %rdi, %rax\n", orig_asm, ";"))

        # Reject no-op toggle (unchanged text)
        with self.assertRaises(AssertionError):
            verify_comment_toggle_roundtrip(orig_cpp, orig_cpp, orig_cpp, "//")

        # Reject wrong comment prefix
        with self.assertRaises(AssertionError):
            verify_comment_toggle_roundtrip(orig_f90, orig_f90.replace("n = 7", "// n = 7"), orig_f90, "!")

        # Reject dirty restore (failed to round-trip back to original)
        with self.assertRaises(AssertionError):
            verify_comment_toggle_roundtrip(orig_cpp, comm_cpp, "    int x = 43;\n", "//")

    def test_detect_polyglot_toolchains_reports_present_and_missing_binaries(self) -> None:
        fake_present = {
            "gcc": "/usr/bin/gcc",
            "g++": "/usr/bin/g++",
            "gfortran": "/usr/bin/gfortran",
            "rustc": "/usr/bin/rustc",
            "zig": "/usr/bin/zig",
            "odin": "/usr/bin/odin",
            "as": "/usr/bin/as",
        }
        detected = detect_polyglot_toolchains(which_fn=lambda name: fake_present.get(name))
        self.assertEqual(set(detected.keys()), set(POLYGLOT_TOOLCHAINS))
        self.assertEqual(detected["gcc"], "/usr/bin/gcc")
        self.assertEqual(detected["g++"], "/usr/bin/g++")
        self.assertEqual(detected["odin"], "/usr/bin/odin")
        self.assertIsNone(detected["aarch64-linux-gnu-as"])

        all_missing = detect_polyglot_toolchains(which_fn=lambda _name: None)
        self.assertTrue(all(v is None for v in all_missing.values()))

    def test_verify_refactor_diff_preview_and_summary_table(self) -> None:
        diff = "--- a/particle_model.hpp\n+++ b/particle_model.hpp\n@@ -10,2 +10,5 @@\n+    ParticleState(int id, double mass);\n"
        self.assertTrue(verify_refactor_diff_preview(diff, expected_tokens=("ParticleState",)))

        with self.assertRaises(AssertionError):
            verify_refactor_diff_preview("", expected_tokens=("ParticleState",))

        with self.assertRaises(AssertionError):
            verify_refactor_diff_preview("plain text with no diff markers", expected_tokens=("plain",))

        table = format_refactor_summary_table(
            [
                {"language": "cpp", "action": "Generate Constructor", "status": "PASS", "details": "g++ ok"},
                {"language": "fortran", "action": "Toggle Comment (!)", "status": "PASS", "details": "roundtrip ok"},
            ]
        )
        self.assertIn("language", table)
        self.assertIn("Generate Constructor", table)
        self.assertIn("fortran", table)


if __name__ == "__main__":
    unittest.main()
