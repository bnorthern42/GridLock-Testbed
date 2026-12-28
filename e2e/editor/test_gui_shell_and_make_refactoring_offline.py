#!/usr/bin/env python3
"""Offline unit tests for e2e/editor/test_gui_shell_and_make_refactoring.py
(`T-067` shell script syntax, `#` comment toggle, and opt-in linter gating).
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

from e2e.editor.test_gui_shell_and_make_refactoring import (  # noqa: E402
    apply_hash_comment_toggle,
    detect_shell_lint_tools,
    EXTERNAL_TOOLCHAIN_ENV_VAR,
    format_shell_make_refactor_report,
    run_opt_in_make_dry_run,
    run_opt_in_shell_syntax_check,
    SHELL_DIALECT_SPECS,
    should_run_external_toolchains,
    verify_hash_comment_roundtrip,
    verify_makefile_recipe_tabs_intact,
    write_makefile_refactor_fixture,
    write_shell_dialect_fixtures,
)


class TestGuiShellAndMakeRefactoringOffline(unittest.TestCase):
    """Offline unit tests for shell script fixtures, `#` comment round-trip
    verification, and opt-in shell linter gating.
    """

    def test_write_shell_dialect_fixtures_creates_all_five_dialects(self) -> None:
        """Fixture writer creates .sh, .bash, .fish, .zsh, and .csh scripts."""
        expected_dialects = ("sh", "bash", "fish", "zsh", "csh")
        self.assertEqual(
            tuple(spec["dialect"] for spec in SHELL_DIALECT_SPECS),
            expected_dialects,
        )
        with tempfile.TemporaryDirectory(prefix="gl_sh_off_") as td:
            ws = Path(td)
            fixtures = write_shell_dialect_fixtures(ws)
            for dialect in expected_dialects:
                self.assertIn(dialect, fixtures)
                script_path = fixtures[dialect]
                self.assertTrue(script_path.is_file(), f"Missing {dialect} fixture")
                txt = script_path.read_text(encoding="utf-8")
                self.assertTrue(txt.startswith("#!"), f"Missing shebang in {script_path.name}")
                self.assertNotIn("\u2014", txt)
            self.assertIn("#!/bin/sh", fixtures["sh"].read_text(encoding="utf-8"))
            self.assertIn("#!/usr/bin/env bash", fixtures["bash"].read_text(encoding="utf-8"))
            self.assertIn("function ", fixtures["fish"].read_text(encoding="utf-8"))
            self.assertIn("zsh", fixtures["zsh"].read_text(encoding="utf-8"))
            self.assertIn("endif", fixtures["csh"].read_text(encoding="utf-8"))
            self.assertFalse((REPO_ROOT / "Makefile").exists())

    def test_hash_comment_toggle_roundtrip_helper(self) -> None:
        """`#` comment toggle inserts `# ` cleanly and restores exact original."""
        original = (
            "#!/bin/sh\n"
            "deploy_release() {\n"
            '  TARGET_DIR="build_out"\n'
            '  echo "deploying $TARGET_DIR"\n'
            "}\n"
        )
        commented = apply_hash_comment_toggle(original, 3)
        self.assertIn('  # TARGET_DIR="build_out"\n', commented)
        restored = apply_hash_comment_toggle(commented, 3)
        self.assertEqual(restored, original)
        verify_hash_comment_roundtrip(original, commented, restored, target_line=3)

        with self.assertRaises(AssertionError):
            verify_hash_comment_roundtrip(original, original, restored, target_line=3)
        with self.assertRaises(AssertionError):
            verify_hash_comment_roundtrip(original, commented, commented, target_line=3)

    def test_shell_lint_tool_detector_and_opt_in_env_gate(self) -> None:
        """Opt-in shellcheck/sh/bash/fish/zsh checks stay SKIP unless enabled."""
        self.assertEqual(EXTERNAL_TOOLCHAIN_ENV_VAR, "GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS")
        self.assertFalse(should_run_external_toolchains({}))
        self.assertFalse(should_run_external_toolchains({EXTERNAL_TOOLCHAIN_ENV_VAR: "0"}))
        self.assertTrue(should_run_external_toolchains({EXTERNAL_TOOLCHAIN_ENV_VAR: "1"}))

        detected = detect_shell_lint_tools(
            lambda name: f"/usr/bin/{name}" if name in ("sh", "bash", "shellcheck") else None
        )
        self.assertEqual(
            detected,
            {
                "sh": True,
                "bash": True,
                "fish": False,
                "zsh": False,
                "shellcheck": True,
            },
        )

        with tempfile.TemporaryDirectory(prefix="gl_sh_gate_") as td:
            fx = write_shell_dialect_fixtures(Path(td))
            st_off, det_off = run_opt_in_shell_syntax_check("sh", fx["sh"], env={})
            self.assertEqual(st_off, "SKIP")
            self.assertIn(EXTERNAL_TOOLCHAIN_ENV_VAR, det_off)

            st_miss, det_miss = run_opt_in_shell_syntax_check(
                "fish",
                fx["fish"],
                env={EXTERNAL_TOOLCHAIN_ENV_VAR: "1"},
                which_fn=lambda _name: None,
            )
            self.assertEqual(st_miss, "SKIP")
            self.assertIn("fish", det_miss)

    def test_format_shell_make_refactor_report_renders_ascii_table(self) -> None:
        """Summary table renders dialect rows cleanly with zero em-dashes."""
        table = format_shell_make_refactor_report(
            [
                {
                    "dialect": "bash",
                    "check": "comment_toggle",
                    "status": "PASS",
                    "details": "# round-trip restored exact content",
                },
            ]
        )
        self.assertIn("bash", table)
        self.assertIn("comment_toggle", table)
        self.assertIn("PASS", table)
        self.assertNotIn("\u2014", table)

    def test_write_makefile_refactor_fixture_and_tab_verifier(self) -> None:
        """T-068: Makefile fixture writes vars, .PHONY, and tab-indented recipes."""
        with tempfile.TemporaryDirectory(prefix="gl_mk_off_") as td:
            ws = Path(td)
            fx = write_makefile_refactor_fixture(ws)
            mk_path = fx["makefile"]
            self.assertTrue(mk_path.is_file())
            self.assertEqual(mk_path.name, "Makefile")
            self.assertFalse(fx["sentinel"].exists())
            self.assertFalse((REPO_ROOT / "Makefile").exists())

            txt = mk_path.read_text(encoding="utf-8")
            for needle in ("CC :=", "CFLAGS =", "SRCS :=", ".PHONY:", "clean:", "check:"):
                self.assertIn(needle, txt)

            recipe_markers = fx["recipe_markers"]
            verify_makefile_recipe_tabs_intact(txt, recipe_markers)

            # Tab-safe '#' comment toggle preserves leading '\t'.
            recipe_line = next(
                idx
                for idx, ln in enumerate(txt.splitlines(), start=1)
                if recipe_markers[0] in ln
            )
            commented = apply_hash_comment_toggle(txt, recipe_line)
            self.assertIn(f"\t# {recipe_markers[0]}", commented)
            verify_makefile_recipe_tabs_intact(commented, recipe_markers)
            restored = apply_hash_comment_toggle(commented, recipe_line)
            verify_hash_comment_roundtrip(txt, commented, restored, target_line=recipe_line)

            # Corrupting tabs to spaces MUST fail tab verification.
            corrupted = txt.replace("\t", "    ")
            with self.assertRaises(AssertionError):
                verify_makefile_recipe_tabs_intact(corrupted, recipe_markers)

    def test_opt_in_make_dry_run_gate(self) -> None:
        """T-068: make -n validation stays SKIP unless opt-in env and make exist."""
        with tempfile.TemporaryDirectory(prefix="gl_mk_gate_") as td:
            fx = write_makefile_refactor_fixture(Path(td))
            st_off, det_off = run_opt_in_make_dry_run(fx["makefile"], env={})
            self.assertEqual(st_off, "SKIP")
            self.assertIn(EXTERNAL_TOOLCHAIN_ENV_VAR, det_off)

            st_miss, det_miss = run_opt_in_make_dry_run(
                fx["makefile"],
                env={EXTERNAL_TOOLCHAIN_ENV_VAR: "1"},
                which_fn=lambda _name: None,
            )
            self.assertEqual(st_miss, "SKIP")
            self.assertIn("make", det_miss)


if __name__ == "__main__":
    unittest.main()
