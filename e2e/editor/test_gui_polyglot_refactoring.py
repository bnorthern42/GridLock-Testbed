#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for offline structural AST/ScopeGraph/CFG
refactoring across Rust, Zig, Odin, and Assembly (NASM + GAS x86-64, AArch64,
ARM32) (`T-061`).

Default runs assert pure-AST/UI behavior (Preview, Cancel, Apply, Undo,
outline, breadcrumb, folding, and Ambiguous `.s` refusal) with zero external
compiler requirements. Live external toolchain compilation checks opt in via
`GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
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
from e2e.editor.polyglot_refactoring_fixtures import (  # noqa: E402, F401
    EXTERNAL_TOOLCHAIN_ENV_VAR,
    format_polyglot_refactor_table,
    POLYGLOT_AST_FIXTURE_KEYS,
    run_opt_in_toolchain_check,
    should_run_external_toolchains,
    verify_polyglot_rewrite_output,
    write_polyglot_ast_fixtures,
)
from e2e.editor.refactoring_helpers import (  # noqa: E402
    _click_preview_button,
    _find_line_number_containing,
    _go_to_line_via_menu,
    _inspect_refactor_menu_states,
    _live_prereqs,
    _open_and_wait_tab,
    _read_preview_diff_text,
    _save_active_file,
    _trigger_dynamic_refactor_action_async,
    _wait_for_refactor_preview_dialog,
    verify_refactor_diff_preview,
)
from e2e.editor.treesitter_polyglot_helpers import (  # noqa: E402
    _query_ast_outline_symbols,
    _run_palette_command,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


def _position_caret_on_token(
    session: GridLockSession,
    wid: str | None,
    file_path: Path,
    token: str,
) -> int:
    """Jump to the 1-based line containing `token` and move right to its column."""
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


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiPolyglotRefactoringLive(unittest.TestCase):
    """Live pyatspi E2E tests for offline structural AST/CFG refactoring across
    Rust, Zig, Odin, and Assembly (NASM + GAS x86-64/AArch64/ARM32) (`T-061`).
    """

    gridlock_bin: str = ""
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert resolved is not None
        cls.gridlock_bin = str(resolved)
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(f"\n[polyglot_refactoring] Coverage Summary:\n{format_polyglot_refactor_table(cls._rows)}\n", flush=True)

    def _verify_outline_breadcrumb_and_folding(
        self,
        session: GridLockSession,
        file_path: Path,
        expected_symbol: str,
        lang_label: str,
    ) -> None:
        wait_for(
            lambda: _find_breadcrumb_button(session.frame, file_path.name) is not None,
            timeout=5.0,
            interval=0.1,
            description=f"EditorBreadcrumbBar showing {file_path.name}",
        )

        def _poll_sym() -> list[str] | None:
            syms = _query_ast_outline_symbols(session)
            return syms if any(expected_symbol in s for s in syms) else None

        syms = wait_for(
            _poll_sym,
            timeout=6.0,
            interval=0.2,
            description=f"AST outline symbol {expected_symbol!r} for {file_path.name}",
        )
        self.assertTrue(any(expected_symbol in s for s in syms))
        self.assertTrue(_run_palette_command(session, ">Editor: Fold All"))
        time.sleep(0.15)
        self.assertTrue(_run_palette_command(session, ">Editor: Unfold All"))
        _assert_frame_responsive(session.frame)
        self._rows.append(
            {
                "language": lang_label,
                "action": "Outline/Breadcrumb/Fold",
                "details": f"@{expected_symbol} + breadcrumb + Fold/Unfold ok",
                "status": "PASS",
            }
        )

    def _run_preview_cancel_apply_undo(
        self,
        session: GridLockSession,
        wid: str | None,
        file_path: Path,
        *,
        lang_label: str,
        menu_prefix: str,
        caret_token: str,
        expected_diff_tokens: Sequence[str],
        expected_after: Sequence[str],
        forbidden_after: Sequence[str] = (),
        prompt_text: str | None = None,
        test_cancel: bool = True,
    ) -> None:
        original = file_path.read_text(encoding="utf-8")

        def _trigger_and_get_preview() -> tuple[Any, Any]:
            _position_caret_on_token(session, wid, file_path, caret_token)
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
                    description=f"Input prompt dialog for {menu_prefix}",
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
            prev_c, hc = _trigger_and_get_preview()
            try:
                diff_c = _read_preview_diff_text(prev_c)
                verify_refactor_diff_preview(diff_c, expected_tokens=tuple(expected_diff_tokens))
                _click_preview_button(session, prev_c, "Cancel")
            finally:
                _finish_helper(hc)
            _save_active_file(session.frame)
            self.assertEqual(
                file_path.read_text(encoding="utf-8"),
                original,
                f"Cancel on {menu_prefix} ({file_path.name}) must leave disk unchanged",
            )

        prev_a, ha = _trigger_and_get_preview()
        try:
            diff_a = _read_preview_diff_text(prev_a)
            verify_refactor_diff_preview(diff_a, expected_tokens=tuple(expected_diff_tokens))
            _click_preview_button(session, prev_a, "Apply")
        finally:
            _finish_helper(ha)

        _save_active_file(session.frame)
        after = file_path.read_text(encoding="utf-8")
        verify_polyglot_rewrite_output(
            original,
            after,
            expected_substrings=expected_after,
            forbidden_substrings=forbidden_after,
        )

        # Undo -> Save -> verify exact original file content restored.
        _invoke_menu(session.frame, "Edit", "Undo")
        time.sleep(0.25)
        _save_active_file(session.frame)
        undone = file_path.read_text(encoding="utf-8")
        self.assertEqual(
            undone,
            original,
            f"Edit -> Undo after {menu_prefix} ({file_path.name}) did not restore original content",
        )
        self._rows.append(
            {
                "language": lang_label,
                "action": menu_prefix,
                "details": ("Cancel+" if test_cancel else "") + "Apply+Undo ok",
                "status": "PASS",
            }
        )

    def test_01_rust_zig_odin_ast_refactors_preview_cancel_apply_undo_outline_fold(self) -> None:
        """T-061: Exercise offline Rust, Zig, and Odin AST/ScopeGraph/CFG
        refactorings (Organize Imports, Invert if, Rename AST) + Outline/Fold.
        """
        with tempfile.TemporaryDirectory(prefix="gl_poly_ref_rzo_") as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            ws = root / "ws"
            cfg.mkdir()
            (cfg / "debugger.conf").write_text(
                "[refactor]\nalways_show_preview=true\n",
                encoding="utf-8",
            )
            fixtures = write_polyglot_ast_fixtures(ws)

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

                # 1. Rust (.rs): Outline/Breadcrumb/Fold, Organize `use`, Invert `if`, Rename AST.
                rs = fixtures["rust"]
                _open_and_wait_tab(sess, rs)
                self._verify_outline_breadcrumb_and_folding(sess, rs, "compute", "rust")
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    rs,
                    lang_label="rust",
                    menu_prefix="Organize `use` Imports",
                    caret_token="use std::io;",
                    expected_diff_tokens=("HashMap",),
                    expected_after=("use std::collections::HashMap;\nuse std::io;",),
                    test_cancel=True,
                )
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    rs,
                    lang_label="rust",
                    menu_prefix="Invert `if` Condition",
                    caret_token="if flag",
                    expected_diff_tokens=("!(flag)",),
                    expected_after=("if !(flag)",),
                    test_cancel=False,
                )
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    rs,
                    lang_label="rust",
                    menu_prefix="Rename Symbol (AST)...",
                    caret_token="temp_val",
                    expected_diff_tokens=("renamed_val",),
                    expected_after=("let renamed_val = x + 1;", "renamed_val * 2"),
                    forbidden_after=("temp_val",),
                    prompt_text="renamed_val",
                    test_cancel=False,
                )

                # 2. Zig (.zig): Outline/Breadcrumb/Fold, Organize `@import`s, Invert `if`.
                zig = fixtures["zig"]
                _open_and_wait_tab(sess, zig)
                self._verify_outline_breadcrumb_and_folding(sess, zig, "compute", "zig")
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    zig,
                    lang_label="zig",
                    menu_prefix="Prune `@import`s",
                    caret_token='@import("std")',
                    expected_diff_tokens=("unused_builtin",),
                    expected_after=('const std = @import("std");',),
                    forbidden_after=("unused_builtin",),
                    test_cancel=True,
                )
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    zig,
                    lang_label="zig",
                    menu_prefix="Invert `if` Condition",
                    caret_token="if (flag)",
                    expected_diff_tokens=("!(flag)",),
                    expected_after=("if (!(flag))",),
                    test_cancel=False,
                )

                # 3. Odin (.odin): Outline/Breadcrumb/Fold, Organize `import`s, Invert `if`.
                odin = fixtures["odin"]
                _open_and_wait_tab(sess, odin)
                self._verify_outline_breadcrumb_and_folding(sess, odin, "compute", "odin")
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    odin,
                    lang_label="odin",
                    menu_prefix="Prune `import`s",
                    caret_token='import "core:os"',
                    expected_diff_tokens=("core:os",),
                    expected_after=('import "core:fmt"',),
                    forbidden_after=('import "core:os"',),
                    test_cancel=True,
                )
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    odin,
                    lang_label="odin",
                    menu_prefix="Invert `if` Condition",
                    caret_token="if flag",
                    expected_diff_tokens=("!(flag)",),
                    expected_after=("if !(flag)",),
                    test_cancel=False,
                )

    def test_02_assembly_nasm_gas_x86_aarch64_arm32_and_ambiguous_refusal(self) -> None:
        """T-061: Exercise offline Assembly AST refactorings across NASM and
        GAS (x86-64, AArch64, ARM32) plus Ambiguous `.s` dialect refusal.
        """
        with tempfile.TemporaryDirectory(prefix="gl_poly_ref_asm_") as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            ws = root / "ws"
            cfg.mkdir()
            (cfg / "debugger.conf").write_text(
                "[refactor]\nalways_show_preview=true\n",
                encoding="utf-8",
            )
            fixtures = write_polyglot_ast_fixtures(ws)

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

                # 1. NASM (.nasm): Outline/Breadcrumb/Fold + Inline Equate (`SCALE_VAL` -> `4`).
                nasm = fixtures["asm_nasm"]
                _open_and_wait_tab(sess, nasm)
                self._verify_outline_breadcrumb_and_folding(sess, nasm, "compute_nasm", "asm_nasm")
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    nasm,
                    lang_label="asm_nasm",
                    menu_prefix="Inline Equate / Constant",
                    caret_token="SCALE_VAL",
                    expected_diff_tokens=("4",),
                    expected_after=("add rax, 4",),
                    test_cancel=True,
                )

                # 2. GAS x86-64 (.s): Outline/Breadcrumb/Fold + Inline Equate (`FACTOR` -> `8`).
                x86 = fixtures["asm_gas_x86_64"]
                _open_and_wait_tab(sess, x86)
                self._verify_outline_breadcrumb_and_folding(sess, x86, "compute_x86", "asm_gas_x86_64")
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    x86,
                    lang_label="asm_gas_x86_64",
                    menu_prefix="Inline Equate / Constant",
                    caret_token="FACTOR",
                    expected_diff_tokens=("8",),
                    expected_after=("$8",),
                    test_cancel=True,
                )

                # 3. GAS AArch64 (.s): Outline/Breadcrumb/Fold + Inline Equate (`SHIFT_K` -> `2`).
                arm64 = fixtures["asm_gas_aarch64"]
                _open_and_wait_tab(sess, arm64)
                self._verify_outline_breadcrumb_and_folding(sess, arm64, "compute_arm64", "asm_gas_aarch64")
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    arm64,
                    lang_label="asm_gas_aarch64",
                    menu_prefix="Inline Equate / Constant",
                    caret_token="SHIFT_K",
                    expected_diff_tokens=("2",),
                    expected_after=("#2",),
                    test_cancel=False,
                )

                # 4. GAS ARM32 (.s): Outline/Breadcrumb/Fold + Inline Equate (`BIAS_K` -> `3`).
                arm32 = fixtures["asm_gas_arm32"]
                _open_and_wait_tab(sess, arm32)
                self._verify_outline_breadcrumb_and_folding(sess, arm32, "compute_arm32", "asm_gas_arm32")
                self._run_preview_cancel_apply_undo(
                    sess,
                    wid,
                    arm32,
                    lang_label="asm_gas_arm32",
                    menu_prefix="Inline Equate / Constant",
                    caret_token="BIAS_K",
                    expected_diff_tokens=("3",),
                    expected_after=("#3",),
                    test_cancel=False,
                )

                # 5. Ambiguous `.s` dialect refusal: dialect-dependent actions disabled, disk untouched.
                ambig = fixtures["asm_ambiguous"]
                orig_ambig = ambig.read_text(encoding="utf-8")
                _open_and_wait_tab(sess, ambig)
                _go_to_line_via_menu(sess, _find_line_number_containing(ambig, "ambiguous_entry:"))
                ambig_menu = _inspect_refactor_menu_states(sess)
                for action_name in (
                    "Rename Label / Symbol...",
                    "Inline Equate / Constant",
                    "Organize Header Directives",
                ):
                    matched_states = [en for nm, en in ambig_menu.items() if action_name.lower() in nm.lower()]
                    self.assertTrue(matched_states, f"Missing Assembly action {action_name!r} in menu: {ambig_menu}")
                    self.assertFalse(
                        any(matched_states),
                        f"Ambiguous .s dialect must disable {action_name!r}, got: {ambig_menu}",
                    )
                self.assertEqual(ambig.read_text(encoding="utf-8"), orig_ambig)
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "language": "asm_ambiguous",
                        "action": "Ambiguous Dialect Refusal",
                        "details": "dialect-sensitive actions disabled; disk untouched",
                        "status": "PASS",
                    }
                )

    def test_03_opt_in_external_toolchain_compilation_checks(self) -> None:
        """T-061: Opt-in external compiler syntax checks gated behind
        `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`.
        """
        if not should_run_external_toolchains():
            self._rows.append(
                {
                    "language": "external_toolchains",
                    "action": "rustc/zig/odin/nasm/as",
                    "details": f"SKIP ({EXTERNAL_TOOLCHAIN_ENV_VAR}!=1)",
                    "status": "SKIP",
                }
            )
            self.skipTest(
                f"{EXTERNAL_TOOLCHAIN_ENV_VAR}=1 not set; skipping opt-in external polyglot compiler checks"
            )

        with tempfile.TemporaryDirectory(prefix="gl_poly_tc_live_") as td:
            root = Path(td).resolve()
            fixtures = write_polyglot_ast_fixtures(root / "ws")
            scratch = root / "scratch"
            scratch.mkdir()
            checked = 0
            for key in ("rust", "zig", "odin", "asm_nasm", "asm_gas_x86_64", "asm_gas_aarch64", "asm_gas_arm32"):
                st, detail = run_opt_in_toolchain_check(key, fixtures[key], scratch)
                self._rows.append({"language": key, "action": "External Toolchain", "details": detail, "status": st})
                if st == "FAIL":
                    self.fail(f"External toolchain check failed for {key}: {detail}")
                if st == "PASS":
                    checked += 1
            if checked == 0:
                self.skipTest("GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1 set, but no polyglot compilers found on PATH")


if __name__ == "__main__":
    unittest.main()
