"""Live pyatspi E2E mixin for Makefile / GNU Make syntax highlighting,
tab-safe `#` comment toggle, outline/target navigation, AST refactoring
actions (`MakefileRefactorProvider`), and untrusted workspace safety (`T-068`).

Mixed into `TestGuiShellAndMakeRefactoringLive` in
`e2e/editor/test_gui_shell_and_make_refactoring.py`.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _find_visible_dialogs,
    _finish_helper,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _find_breadcrumb_button,
    _invoke_menu,
    _xdo,
)
from e2e.editor.refactoring_helpers import (  # noqa: E402
    _click_preview_button,
    _find_line_number_containing,
    _go_to_line_via_menu,
    _inspect_refactor_menu_states,
    _open_and_wait_tab,
    _read_preview_diff_text,
    _save_active_file,
    _trigger_dynamic_refactor_action_async,
    _wait_for_refactor_preview_dialog,
    verify_refactor_diff_preview,
)
from e2e.editor.shell_make_refactoring_fixtures import (  # noqa: E402
    apply_hash_comment_toggle,
    EXTERNAL_TOOLCHAIN_ENV_VAR,
    run_opt_in_make_dry_run,
    should_run_external_toolchains,
    verify_hash_comment_roundtrip,
    verify_makefile_recipe_tabs_intact,
    write_make_sentinel_wrapper,
    write_makefile_refactor_fixture,
)
from e2e.editor.treesitter_polyglot_helpers import (  # noqa: E402
    _capture_x11_window,
    _editor_crop_box_for_tab,
    _query_ast_outline_symbols,
    _run_palette_command,
    analyze_editor_color_diversity,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
)


def _position_caret_on_makefile_token(
    session: GridLockSession,
    wid: str | None,
    file_path: Path,
    token: str,
) -> int:
    """Move editor caret onto `token` inside `file_path`."""
    lines = file_path.read_text(encoding="utf-8").splitlines()
    for idx, line in enumerate(lines, start=1):
        col = line.find(token)
        if col >= 0:
            _go_to_line_via_menu(session, idx)
            if wid:
                _xdo("windowactivate", "--sync", wid)
                time.sleep(0.08)
                steps = col + 1
                if steps > 0:
                    _xdo("key", "--delay", "12", *(["Right"] * steps))
                time.sleep(0.1)
            return idx
    raise AssertionError(f"Token {token!r} not found in {file_path.name}")


class MakeRefactoringCasesMixin:
    """Live Makefile syntax, outline, tab-safe comment, and AST refactor tests (`T-068`)."""

    def _run_makefile_ast_refactor(
        self,
        session: GridLockSession,
        wid: str | None,
        mk_path: Path,
        *,
        menu_prefix: str,
        caret_token: str,
        expected_diff_tokens: Sequence[str],
        expected_after: Sequence[str],
        recipe_markers: Sequence[str],
        forbidden_after: Sequence[str] = (),
        prompt_text: str | None = None,
        test_cancel: bool = True,
    ) -> None:
        original = mk_path.read_text(encoding="utf-8")

        def _open_preview() -> tuple[Any, Any]:
            _position_caret_on_makefile_token(session, wid, mk_path, caret_token)
            helper = _trigger_dynamic_refactor_action_async(session.pid or 0, menu_prefix)
            if prompt_text is not None:
                prompt_dlg = wait_for(
                    lambda: next(
                        (
                            d
                            for d in _find_visible_dialogs(session.app, session.frame)
                            if find_first(d, role="text", max_depth=8) is not None
                            and find_first(d, role="button", name="OK", max_depth=8) is not None
                            and "preview" not in _safe_node_name(d).lower()
                        ),
                        None,
                    ),
                    timeout=6.0,
                    interval=0.1,
                    description=f"Rename/input prompt dialog for {menu_prefix}",
                )
                edit = find_first(prompt_dlg, role="text", max_depth=8)
                ok_btn = find_first(prompt_dlg, role="button", name="OK", max_depth=8)
                self.assertIsNotNone(edit)
                self.assertIsNotNone(ok_btn)
                set_text(edit, prompt_text)
                invoke_action(ok_btn, "Press")
            prev = _wait_for_refactor_preview_dialog(session)
            return prev, helper

        if test_cancel:
            prev_c, hc = _open_preview()
            try:
                diff_c = _read_preview_diff_text(prev_c)
                verify_refactor_diff_preview(diff_c, expected_tokens=tuple(expected_diff_tokens))
                _click_preview_button(session, prev_c, "Cancel")
            finally:
                _finish_helper(hc)
            _save_active_file(session.frame)
            self.assertEqual(
                mk_path.read_text(encoding="utf-8"),
                original,
                f"Cancel on Makefile {menu_prefix!r} must leave disk unchanged",
            )

        prev_a, ha = _open_preview()
        try:
            diff_a = _read_preview_diff_text(prev_a)
            verify_refactor_diff_preview(diff_a, expected_tokens=tuple(expected_diff_tokens))
            _click_preview_button(session, prev_a, "Apply")
        finally:
            _finish_helper(ha)
        _save_active_file(session.frame)
        after = mk_path.read_text(encoding="utf-8")
        for needle in expected_after:
            self.assertIn(needle, after, f"Expected {needle!r} after {menu_prefix!r}:\n{after}")
        for bad in forbidden_after:
            self.assertNotIn(bad, after, f"Unexpected {bad!r} after {menu_prefix!r}:\n{after}")
        verify_makefile_recipe_tabs_intact(after, recipe_markers)

        _invoke_menu(session.frame, "Edit", "Undo")
        time.sleep(0.25)
        _save_active_file(session.frame)
        self.assertEqual(
            mk_path.read_text(encoding="utf-8"),
            original,
            f"Edit -> Undo after Makefile {menu_prefix!r} did not restore original content",
        )

    def test_04_makefile_syntax_zero_clangd_tab_comment_outline_jump_and_untrusted(self) -> None:
        """T-068: Open disposable Makefile in an untrusted workspace; verify
        syntax highlighting, zero clangd, zero make invocation, outline +
        target jump, folding, and tab-preserving `#` comment toggle.
        """
        prev_path = os.environ.get("PATH", "")
        try:
            with tempfile.TemporaryDirectory(prefix="gl_mk_e2e_") as td:
                root = Path(td).resolve()
                cfg = root / "cfg_untrusted"
                ws = root / "ws_make"
                shots = root / "shots"
                fake_bin = root / "fake_bin"
                make_ran_sentinel = root / "make_wrapper_ran.txt"
                cfg.mkdir()
                shots.mkdir()

                fx = write_makefile_refactor_fixture(ws)
                mk_path: Path = fx["makefile"]
                recipe_markers: tuple[str, ...] = fx["recipe_markers"]
                write_make_sentinel_wrapper(fake_bin, make_ran_sentinel)

                os.environ["PATH"] = f"{fake_bin}{os.pathsep}{prev_path}"
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                    if wid:
                        _resize_x11_window(wid, 1440, 900)
                        time.sleep(0.25)

                    original = mk_path.read_text(encoding="utf-8")
                    _open_and_wait_tab(sess, mk_path)
                    wait_for(
                        lambda: _find_breadcrumb_button(sess.frame, "Makefile") is not None,
                        timeout=6.0,
                        interval=0.1,
                        description="Breadcrumb visible for Makefile",
                    )
                    time.sleep(0.35)

                    # 1. Chromatic syntax highlighting + zero clangd + zero untrusted make.
                    shot = shots / "makefile.png"
                    chrom: int | None = None
                    if wid and _capture_x11_window(wid, shot):
                        stats = analyze_editor_color_diversity(
                            shot,
                            _editor_crop_box_for_tab(sess.frame, "Makefile"),
                        )
                        if stats:
                            chrom = int(stats.get("chromatic_fg_buckets", 0))
                            self.assertGreaterEqual(
                                chrom,
                                2,
                                f"[makefile] Expected >= 2 chromatic syntax colors, got {chrom}",
                            )
                    self._assert_no_clangd_descendant(sess.pid, "makefile")
                    self.assertFalse(make_ran_sentinel.exists(), "Untrusted Makefile open must NOT execute make")
                    self.assertFalse(fx["sentinel"].exists(), "Untrusted Makefile sentinel must NOT exist")

                    # 2. Outline symbols (targets + variables) and target navigation jump.
                    def _poll_mk_outline() -> list[str] | None:
                        got = _query_ast_outline_symbols(sess)
                        needed = ("all", "clean", "check", "CC", "CFLAGS")
                        return got if all(any(tok in s for s in got) for tok in needed) else None

                    syms = wait_for(
                        _poll_mk_outline,
                        timeout=6.0,
                        interval=0.2,
                        description="Makefile AST outline targets and variables populated",
                    )
                    self.assertGreaterEqual(len(syms), 5)

                    clean_line = _find_line_number_containing(mk_path, "clean:")
                    _go_to_line_via_menu(sess, 1)
                    self.assertTrue(_run_palette_command(sess, "@clean"))
                    time.sleep(0.2)
                    # Verify cursor actually landed on exact `clean:` line by
                    # toggling `#` comment there and immediately restoring via Undo.
                    _invoke_menu(sess.frame, "Edit", "Toggle Comment")
                    time.sleep(0.2)
                    _save_active_file(sess.frame)
                    jumped_lines = mk_path.read_text(encoding="utf-8").splitlines()
                    self.assertEqual(
                        jumped_lines[clean_line - 1],
                        "# clean:",
                        f"Expected @clean outline jump to land on line {clean_line} ('clean:'), "
                        f"got line {clean_line}={jumped_lines[clean_line - 1]!r}",
                    )
                    _invoke_menu(sess.frame, "Edit", "Undo")
                    time.sleep(0.2)
                    _save_active_file(sess.frame)
                    self.assertEqual(mk_path.read_text(encoding="utf-8"), original)

                    # 3. Fold All / Unfold All cleanly.
                    self.assertTrue(_run_palette_command(sess, ">Editor: Fold All"))
                    time.sleep(0.12)
                    self.assertTrue(_run_palette_command(sess, ">Editor: Unfold All"))
                    _assert_frame_responsive(sess.frame)

                    # 4. Tab-preserving Edit -> Toggle Comment (`#`) on recipe line.
                    recipe_line = _find_line_number_containing(mk_path, recipe_markers[0])
                    _go_to_line_via_menu(sess, recipe_line)
                    _invoke_menu(sess.frame, "Edit", "Toggle Comment")
                    time.sleep(0.2)
                    _save_active_file(sess.frame)
                    commented = mk_path.read_text(encoding="utf-8")
                    self.assertEqual(
                        commented,
                        apply_hash_comment_toggle(original, recipe_line),
                        "Makefile recipe comment toggle must insert '# ' after leading TAB",
                    )
                    verify_makefile_recipe_tabs_intact(commented, recipe_markers)

                    _go_to_line_via_menu(sess, recipe_line)
                    _invoke_menu(sess.frame, "Edit", "Toggle Comment")
                    time.sleep(0.2)
                    _save_active_file(sess.frame)
                    restored = mk_path.read_text(encoding="utf-8")
                    verify_hash_comment_roundtrip(
                        original,
                        commented,
                        restored,
                        target_line=recipe_line,
                    )
                    verify_makefile_recipe_tabs_intact(restored, recipe_markers)

                    # 5. Confirm zero untrusted make executions across the full workflow.
                    self.assertFalse(make_ran_sentinel.exists(), "make wrapper was unexpectedly invoked")
                    self.assertFalse(fx["sentinel"].exists(), "Makefile sentinel file was unexpectedly created")

                    chrom_note = f"chromatic={chrom}" if chrom is not None else "render=ok"
                    self._record(
                        "makefile",
                        "syntax_outline_tab_comment",
                        f"{chrom_note}; clangd=0; make=0; @clean->Ln{clean_line}; \\t+# round-trip ok",
                    )
        finally:
            os.environ["PATH"] = prev_path

    def test_05_makefile_ast_refactors_preview_cancel_apply_undo_and_tab_safety(self) -> None:
        """T-068: Exercise AST-backed MakefileRefactorProvider actions (Rename,
        Convert Assignment, Add Target to .PHONY) verifying Preview, Cancel,
        Apply, Undo, and tab preservation in recipes.
        """
        prev_path = os.environ.get("PATH", "")
        try:
            with tempfile.TemporaryDirectory(prefix="gl_mk_ref_") as td:
                root = Path(td).resolve()
                cfg = root / "cfg_untrusted"
                ws = root / "ws_make_ref"
                fake_bin = root / "fake_bin"
                make_ran_sentinel = root / "make_wrapper_ran.txt"
                cfg.mkdir()
                (cfg / "debugger.conf").write_text(
                    "[refactor]\nalways_show_preview=true\n",
                    encoding="utf-8",
                )
                fx = write_makefile_refactor_fixture(ws)
                mk_path: Path = fx["makefile"]
                recipe_markers: tuple[str, ...] = fx["recipe_markers"]
                write_make_sentinel_wrapper(fake_bin, make_ran_sentinel)

                os.environ["PATH"] = f"{fake_bin}{os.pathsep}{prev_path}"
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    wid = _find_x11_window_id(sess.pid) if os.environ.get("DISPLAY") else None
                    if wid:
                        _resize_x11_window(wid, 1440, 900)
                        time.sleep(0.25)

                    _open_and_wait_tab(sess, mk_path)
                    _position_caret_on_makefile_token(sess, wid, mk_path, "TARGET_BIN")
                    menu_states = _inspect_refactor_menu_states(sess)
                    for expected_action in (
                        "Rename Variable / Target / Macro...",
                        "Convert Assignment",
                        "Add Target to .PHONY",
                        "Organize .PHONY",
                        "Toggle Line Comment",
                    ):
                        matched = [
                            en for nm, en in menu_states.items() if expected_action.lower() in nm.lower()
                        ]
                        self.assertTrue(
                            any(matched),
                            f"Expected enabled Makefile refactor {expected_action!r}: {menu_states}",
                        )

                    # 1. Rename Variable TARGET_BIN -> OUTPUT_ELF (Preview + Cancel + Apply + Undo).
                    self._run_makefile_ast_refactor(
                        sess,
                        wid,
                        mk_path,
                        menu_prefix="Rename Variable / Target / Macro...",
                        caret_token="TARGET_BIN",
                        expected_diff_tokens=("OUTPUT_ELF",),
                        expected_after=("OUTPUT_ELF := app_demo", "$(OUTPUT_ELF)"),
                        forbidden_after=("TARGET_BIN",),
                        recipe_markers=(
                            "$(CC) $(CFLAGS) -o $(OUTPUT_ELF) $(SRCS)",
                            "rm -f $(OUTPUT_ELF)",
                            recipe_markers[2],
                        ),
                        prompt_text="OUTPUT_ELF",
                        test_cancel=True,
                    )

                    # 2. Convert Assignment (`CFLAGS = ...` -> `CFLAGS := ...`).
                    self._run_makefile_ast_refactor(
                        sess,
                        wid,
                        mk_path,
                        menu_prefix="Convert Assignment",
                        caret_token="CFLAGS = -g -O0 -Wall",
                        expected_diff_tokens=("CFLAGS :=",),
                        expected_after=("CFLAGS := -g -O0 -Wall",),
                        recipe_markers=recipe_markers,
                        test_cancel=False,
                    )

                    # 3. Add Target to .PHONY (`check:` -> `.PHONY: ... check`).
                    self._run_makefile_ast_refactor(
                        sess,
                        wid,
                        mk_path,
                        menu_prefix="Add Target to .PHONY",
                        caret_token="check:",
                        expected_diff_tokens=(".PHONY:", "check"),
                        expected_after=(".PHONY: all clean check",),
                        recipe_markers=recipe_markers,
                        test_cancel=False,
                    )

                    self._assert_no_clangd_descendant(sess.pid, "makefile:refactor")
                    self.assertFalse(make_ran_sentinel.exists(), "AST Makefile refactor must never invoke make")
                    self.assertFalse(fx["sentinel"].exists(), "Makefile sentinel must not exist")
                    self._record(
                        "makefile",
                        "ast_refactors_tab_safe",
                        "Rename(Cancel+Apply+Undo) + ConvertAssignment + SyncPhony; tabs intact; make=0",
                    )
        finally:
            os.environ["PATH"] = prev_path

    def test_06_opt_in_make_dry_run_syntax_validation(self) -> None:
        """T-068: Opt-in `make -n -f <tmp_makefile> all` syntax validation gated
        behind `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1` and `shutil.which("make")`.
        """
        if not should_run_external_toolchains():
            self._record(
                "makefile",
                "opt_in_make_n",
                f"SKIP ({EXTERNAL_TOOLCHAIN_ENV_VAR}!=1)",
                status="SKIP",
            )
            self.skipTest(
                f"{EXTERNAL_TOOLCHAIN_ENV_VAR}=1 not set; skipping opt-in make -n validation"
            )

        with tempfile.TemporaryDirectory(prefix="gl_mk_dry_") as td:
            fx = write_makefile_refactor_fixture(Path(td))
            st, detail = run_opt_in_make_dry_run(fx["makefile"], target="all")
            self._record("makefile", "opt_in_make_n", detail, status=st)
            if st == "SKIP":
                self.skipTest(detail)
            if st == "FAIL":
                self.fail(detail)
            self.assertFalse(fx["sentinel"].exists(), "make -n must not execute sentinel_probe")
