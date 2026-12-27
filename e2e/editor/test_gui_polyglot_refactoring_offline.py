#!/usr/bin/env python3
"""Offline unit tests for e2e/editor/test_gui_polyglot_refactoring.py.

Verifies disposable Rust, Zig, Odin, NASM, GAS (x86-64/AArch64/ARM32), and
ambiguous `.s` fixture writers, AST rewrite verification helpers, and opt-in
`GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` gating without requiring a live display.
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

from e2e.editor.test_gui_polyglot_refactoring import (  # noqa: E402
    EXTERNAL_TOOLCHAIN_ENV_VAR,
    format_polyglot_refactor_table,
    POLYGLOT_AST_FIXTURE_KEYS,
    run_opt_in_toolchain_check,
    should_run_external_toolchains,
    verify_polyglot_rewrite_output,
    write_polyglot_ast_fixtures,
)


class TestGuiPolyglotRefactoringOffline(unittest.TestCase):
    """Offline contract tests for polyglot AST/CFG refactoring fixtures."""

    def test_write_polyglot_ast_fixtures_covers_all_required_languages(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gl_poly_ast_off_") as td:
            ws = Path(td)
            fixtures = write_polyglot_ast_fixtures(ws)
            for key in POLYGLOT_AST_FIXTURE_KEYS:
                self.assertIn(key, fixtures, f"Missing polyglot AST fixture key: {key}")
                self.assertTrue(fixtures[key].is_file(), f"Fixture file not written: {fixtures[key]}")

            self.assertEqual(fixtures["rust"].suffix, ".rs")
            self.assertEqual(fixtures["zig"].suffix, ".zig")
            self.assertEqual(fixtures["odin"].suffix, ".odin")
            self.assertEqual(fixtures["asm_nasm"].suffix, ".nasm")
            self.assertEqual(fixtures["asm_gas_x86_64"].suffix, ".s")
            self.assertEqual(fixtures["asm_gas_aarch64"].suffix, ".s")
            self.assertEqual(fixtures["asm_gas_arm32"].suffix, ".s")
            self.assertEqual(fixtures["asm_ambiguous"].suffix, ".s")

            self.assertIn("use std::io;", fixtures["rust"].read_text(encoding="utf-8"))
            self.assertIn("@import", fixtures["zig"].read_text(encoding="utf-8"))
            self.assertIn("import \"core:os\"", fixtures["odin"].read_text(encoding="utf-8"))
            self.assertIn("%define SCALE_VAL", fixtures["asm_nasm"].read_text(encoding="utf-8"))
            self.assertIn(".equ FACTOR", fixtures["asm_gas_x86_64"].read_text(encoding="utf-8"))
            self.assertIn("add x0, x0, x1", fixtures["asm_gas_aarch64"].read_text(encoding="utf-8"))
            self.assertIn("bx lr", fixtures["asm_gas_arm32"].read_text(encoding="utf-8"))

    def test_verify_polyglot_rewrite_output_accepts_expected_and_rejects_unchanged(self) -> None:
        before = "use std::io;\nuse std::collections::HashMap;\n"
        after = "use std::collections::HashMap;\nuse std::io;\n"
        verify_polyglot_rewrite_output(
            before,
            after,
            expected_substrings=("use std::collections::HashMap;\nuse std::io;",),
            forbidden_substrings=("use std::io;\nuse std::collections::HashMap;",),
        )
        with self.assertRaises(AssertionError):
            verify_polyglot_rewrite_output(before, before, expected_substrings=("use std::io;",))
        with self.assertRaises(AssertionError):
            verify_polyglot_rewrite_output(before, after, expected_substrings=("missing_token",))
        with self.assertRaises(AssertionError):
            verify_polyglot_rewrite_output(
                before,
                after,
                expected_substrings=("use std::io;",),
                forbidden_substrings=("HashMap",),
            )

    def test_external_toolchain_env_gate_defaults_to_skip(self) -> None:
        self.assertEqual(EXTERNAL_TOOLCHAIN_ENV_VAR, "GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS")
        self.assertFalse(should_run_external_toolchains({}))
        self.assertFalse(should_run_external_toolchains({EXTERNAL_TOOLCHAIN_ENV_VAR: "0"}))
        self.assertTrue(should_run_external_toolchains({EXTERNAL_TOOLCHAIN_ENV_VAR: "1"}))

        with tempfile.TemporaryDirectory(prefix="gl_poly_tc_off_") as td:
            root = Path(td)
            fixtures = write_polyglot_ast_fixtures(root / "ws")
            scratch = root / "scratch"
            scratch.mkdir()
            status, detail = run_opt_in_toolchain_check("rust", fixtures["rust"], scratch, env={})
            self.assertEqual(status, "SKIP")
            self.assertIn("GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS", detail)

            # Even when opt-in is enabled, a missing compiler must report SKIP cleanly.
            status2, detail2 = run_opt_in_toolchain_check(
                "rust",
                fixtures["rust"],
                scratch,
                env={EXTERNAL_TOOLCHAIN_ENV_VAR: "1"},
                which_fn=lambda _cmd: None,
            )
            self.assertEqual(status2, "SKIP")
            self.assertIn("not installed", detail2.lower())

    def test_format_polyglot_refactor_table_renders_columns(self) -> None:
        table = format_polyglot_refactor_table(
            [
                {
                    "language": "rust",
                    "action": "Organize `use` Imports",
                    "details": "Cancel+Apply+Undo ok",
                    "status": "PASS",
                }
            ]
        )
        self.assertIn("rust", table)
        self.assertIn("Organize `use` Imports", table)
        self.assertIn("PASS", table)


if __name__ == "__main__":
    unittest.main()
