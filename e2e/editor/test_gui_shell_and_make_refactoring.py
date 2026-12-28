#!/usr/bin/env python3
"""Live pyatspi GUI E2E suite for shell script syntax highlighting, zero
`clangd` isolation, `#` comment toggling, outline/folding, and `Refactor` menu
preview/Cancel/Apply/Undo workflows across `sh`, `bash`, `fish`, `zsh`, and
`csh` (`T-067`).

Default runs verify pure offline syntax/editor/refactoring behavior with zero
external shell linters required. Live `sh -n`, `bash -n`, `fish -n`, `zsh -n`,
and `shellcheck` validation opts in via `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _finish_helper,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _find_breadcrumb_button,
    _invoke_menu,
)
from e2e.editor.make_refactoring_cases import (  # noqa: E402
    MakeRefactoringCasesMixin,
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
from e2e.editor.shell_make_refactoring_fixtures import (  # noqa: E402, F401
    apply_hash_comment_toggle,
    detect_shell_lint_tools,
    EXTERNAL_TOOLCHAIN_ENV_VAR,
    find_descendant_process_names,
    format_shell_make_refactor_report,
    run_opt_in_make_dry_run,
    run_opt_in_shell_syntax_check,
    SHELL_DIALECT_SPECS,
    should_run_external_toolchains,
    verify_hash_comment_roundtrip,
    verify_makefile_recipe_tabs_intact,
    write_make_sentinel_wrapper,
    write_makefile_refactor_fixture,
    write_shell_dialect_fixtures,
)
from e2e.editor.treesitter_polyglot_helpers import (  # noqa: E402
    _capture_x11_window,
    _editor_crop_box_for_tab,
    _query_ast_outline_symbols,
    _run_palette_command,
    analyze_editor_color_diversity,
)
from e2e.plugins.test_gui_workspace_trust import (  # noqa: E402
    write_trust_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


def _measure_editor_chromatic_buckets(
    frame: Any,
    wid: str | None,
    tab_name: str,
    scratch_png: Path,
) -> int | None:
    """Capture the showing editor region and return `chromatic_fg_buckets`,
    or `None` if X11 window capture or Pillow are unavailable.
    """
    if not wid or not _capture_x11_window(wid, scratch_png):
        return None
    stats = analyze_editor_color_diversity(
        scratch_png,
        _editor_crop_box_for_tab(frame, tab_name),
    )
    if not stats:
        return None
    return int(stats.get("chromatic_fg_buckets", 0))


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiShellAndMakeRefactoringLive(
    MakeRefactoringCasesMixin,
    unittest.TestCase,
):
    """Live pyatspi E2E tests for shell script syntax highlighting, comment
    toggling, outline/folding, and Refactor menu preview/Cancel/Apply/Undo
    across `sh`, `bash`, `fish`, `zsh`, and `csh` (`T-067`).
    """

    gridlock_bin: str = ""
    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        resolved = resolve_gridlock_bin(
            os.environ.get("GRIDLOCK_BIN"),
            workspace_root=REPO_ROOT,
        )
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
            print(
                f"\n[shell_make_refactoring] Coverage Summary:\n"
                f"{format_shell_make_refactor_report(cls._rows)}\n",
                flush=True,
            )

    def _record(self, dialect: str, check: str, details: str, status: str = "PASS") -> None:
        self._rows.append(
            {
                "dialect": dialect,
                "check": check,
                "status": status,
                "details": details,
            }
        )

    def _assert_no_clangd_descendant(self, pid: int | None, context: str) -> None:
        if not pid:
            return
        comms = find_descendant_process_names(pid)
        self.assertNotIn(
            "clangd",
            comms,
            f"clangd must NOT launch for shell scripts ({context}); descendants={sorted(comms)}",
        )

    def test_01_shell_dialects_syntax_zero_clangd_comment_toggle_and_outline_fold(self) -> None:
        """T-067: Open .sh, .bash, .fish, .zsh, and .csh scripts; verify syntax
        highlighting, zero clangd launch, outline/folding, and `#` comment toggle.
        """
        with tempfile.TemporaryDirectory(prefix="gl_shell_e2e_") as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            ws = root / "ws_shell"
            shots = root / "shots"
            cfg.mkdir()
            shots.mkdir()
            fixtures = write_shell_dialect_fixtures(ws)
            # Trust workspace so clangd absence proves shell routing isolation,
            # not the untrusted-workspace gate.
            write_trust_config(cfg, trusted_workspaces=[ws])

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

                for spec in SHELL_DIALECT_SPECS:
                    dialect = str(spec["dialect"])
                    fpath = fixtures[dialect]
                    token = str(spec["comment_token"])
                    expected_sym = spec["outline_symbol"]
                    original = fpath.read_text(encoding="utf-8")

                    _open_and_wait_tab(sess, fpath)
                    wait_for(
                        lambda fn=fpath.name: _find_breadcrumb_button(sess.frame, fn) is not None,
                        timeout=6.0,
                        interval=0.1,
                        description=f"Breadcrumb visible for {fpath.name}",
                    )
                    time.sleep(0.35)

                    # 1. Chromatic syntax highlighting (when import + Pillow available) + zero clangd.
                    chrom = _measure_editor_chromatic_buckets(
                        sess.frame,
                        wid,
                        fpath.name,
                        shots / f"{dialect}.png",
                    )
                    if chrom is not None:
                        self.assertGreaterEqual(
                            chrom,
                            2,
                            f"[{dialect}] Expected >= 2 chromatic syntax colors for {fpath.name}, got {chrom}",
                        )
                    self._assert_no_clangd_descendant(sess.pid, dialect)

                    # 2. Outline symbols & Fold/Unfold All.
                    if expected_sym:
                        def _poll_sym(sym: str = expected_sym) -> list[str] | None:
                            got = _query_ast_outline_symbols(sess)
                            return got if any(sym in s for s in got) else None

                        syms = wait_for(
                            _poll_sym,
                            timeout=6.0,
                            interval=0.2,
                            description=f"Outline symbol {expected_sym!r} for {fpath.name}",
                        )
                        self.assertTrue(any(expected_sym in s for s in syms))
                    else:
                        # Fish/Csh have no LanguageAstOutlineProvider yet; verify safe query.
                        _ = _query_ast_outline_symbols(sess)

                    self.assertTrue(_run_palette_command(sess, ">Editor: Fold All"))
                    time.sleep(0.12)
                    self.assertTrue(_run_palette_command(sess, ">Editor: Unfold All"))
                    _assert_frame_responsive(sess.frame)

                    # 3. Edit -> Toggle Comment (`#`) round-trip.
                    target_line = _find_line_number_containing(fpath, token)
                    _go_to_line_via_menu(sess, target_line)
                    _invoke_menu(sess.frame, "Edit", "Toggle Comment")
                    time.sleep(0.2)
                    _save_active_file(sess.frame)
                    commented = fpath.read_text(encoding="utf-8")
                    self.assertEqual(
                        commented,
                        apply_hash_comment_toggle(original, target_line),
                        f"[{dialect}] First Edit -> Toggle Comment mismatch on line {target_line}",
                    )

                    _go_to_line_via_menu(sess, target_line)
                    _invoke_menu(sess.frame, "Edit", "Toggle Comment")
                    time.sleep(0.2)
                    _save_active_file(sess.frame)
                    restored = fpath.read_text(encoding="utf-8")
                    verify_hash_comment_roundtrip(
                        original,
                        commented,
                        restored,
                        target_line=target_line,
                    )

                    chrom_note = f"chromatic={chrom}" if chrom is not None else "render=ok"
                    sym_note = f"@{expected_sym}" if expected_sym else "outline=safe"
                    self._record(
                        dialect,
                        "syntax_comment_outline",
                        f"{chrom_note}; clangd=0; {sym_note}; # toggle round-trip ok",
                    )

    def test_02_shell_refactor_menu_preview_cancel_apply_undo_and_unsupported_refusal(self) -> None:
        """T-067: Exercise ShellRefactorProvider via Refactor menu with
        `always_show_preview=true`: verify enabled `Toggle Line Comment`,
        disabled `[LSP]` actions, `RefactorPreviewDialog` diff, Cancel no-op,
        Apply deterministic output, and Edit -> Undo restore.
        """
        with tempfile.TemporaryDirectory(prefix="gl_shell_ref_") as td:
            root = Path(td).resolve()
            cfg = root / "cfg"
            ws = root / "ws_shell_ref"
            cfg.mkdir()
            write_trust_config(cfg, trusted_workspaces=[ws])
            (cfg / "debugger.conf").write_text(
                "[refactor]\nalways_show_preview=true\n",
                encoding="utf-8",
            )
            fixtures = write_shell_dialect_fixtures(ws)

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

                for spec in SHELL_DIALECT_SPECS:
                    dialect = str(spec["dialect"])
                    fpath = fixtures[dialect]
                    token = str(spec["comment_token"])
                    original = fpath.read_text(encoding="utf-8")
                    target_line = _find_line_number_containing(fpath, token)

                    _open_and_wait_tab(sess, fpath)
                    _go_to_line_via_menu(sess, target_line)

                    # 1. Inspect Refactor menu: ShellRefactorProvider's Toggle Line Comment
                    # is enabled, while unsupported [LSP] actions stay disabled cleanly.
                    menu_states = _inspect_refactor_menu_states(sess)
                    toggle_matches = [
                        en for nm, en in menu_states.items() if "toggle line comment" in nm.lower()
                    ]
                    self.assertTrue(
                        any(toggle_matches),
                        f"[{dialect}] Expected enabled 'Toggle Line Comment' in Refactor menu: {menu_states}",
                    )
                    for lsp_label in ("[LSP] Rename Symbol", "[LSP] Code Actions", "[LSP] Find References"):
                        lsp_matches = [
                            en for nm, en in menu_states.items() if lsp_label.lower() in nm.lower()
                        ]
                        self.assertFalse(
                            any(lsp_matches),
                            f"[{dialect}] Unsupported action {lsp_label!r} must stay disabled: {menu_states}",
                        )

                    # 2. Preview -> Cancel leaves disk unchanged.
                    _go_to_line_via_menu(sess, target_line)
                    hc = _trigger_dynamic_refactor_action_async(sess.pid or 0, "Toggle Line Comment")
                    try:
                        prev_c = _wait_for_refactor_preview_dialog(sess)
                        diff_c = _read_preview_diff_text(prev_c)
                        verify_refactor_diff_preview(diff_c, expected_tokens=("#", token.split("=")[0].strip()))
                        _click_preview_button(sess, prev_c, "Cancel")
                    finally:
                        _finish_helper(hc)
                    _save_active_file(sess.frame)
                    self.assertEqual(
                        fpath.read_text(encoding="utf-8"),
                        original,
                        f"[{dialect}] Cancel in RefactorPreviewDialog must leave disk unchanged",
                    )

                    # 3. Preview -> Apply produces deterministic `# ` output.
                    _go_to_line_via_menu(sess, target_line)
                    ha = _trigger_dynamic_refactor_action_async(sess.pid or 0, "Toggle Line Comment")
                    try:
                        prev_a = _wait_for_refactor_preview_dialog(sess)
                        diff_a = _read_preview_diff_text(prev_a)
                        verify_refactor_diff_preview(diff_a, expected_tokens=("#", token.split("=")[0].strip()))
                        _click_preview_button(sess, prev_a, "Apply")
                    finally:
                        _finish_helper(ha)
                    _save_active_file(sess.frame)
                    after = fpath.read_text(encoding="utf-8")
                    self.assertEqual(
                        after,
                        apply_hash_comment_toggle(original, target_line),
                        f"[{dialect}] Apply output did not match deterministic '#' toggle",
                    )

                    # 4. Edit -> Undo restores exact original content.
                    _invoke_menu(sess.frame, "Edit", "Undo")
                    time.sleep(0.2)
                    _save_active_file(sess.frame)
                    self.assertEqual(
                        fpath.read_text(encoding="utf-8"),
                        original,
                        f"[{dialect}] Edit -> Undo did not restore original content",
                    )
                    self._assert_no_clangd_descendant(sess.pid, f"{dialect}:refactor")
                    self._record(
                        dialect,
                        "refactor_preview_flow",
                        "Toggle Line Comment enabled; [LSP] disabled; Preview+Cancel+Apply+Undo ok",
                    )

    def test_03_opt_in_external_shell_syntax_validation(self) -> None:
        """T-067: Opt-in `sh -n`, `bash -n`, `fish -n`, `zsh -n`, and
        `shellcheck` validation gated behind `GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1`.
        """
        if not should_run_external_toolchains():
            self._record(
                "external_linters",
                "sh/bash/fish/zsh/shellcheck",
                f"SKIP ({EXTERNAL_TOOLCHAIN_ENV_VAR}!=1)",
                status="SKIP",
            )
            self.skipTest(
                f"{EXTERNAL_TOOLCHAIN_ENV_VAR}=1 not set; skipping opt-in shell syntax validation"
            )

        with tempfile.TemporaryDirectory(prefix="gl_shell_lint_") as td:
            ws = Path(td).resolve()
            fixtures = write_shell_dialect_fixtures(ws)
            checks = (
                ("sh", fixtures["sh"]),
                ("bash", fixtures["bash"]),
                ("fish", fixtures["fish"]),
                ("zsh", fixtures["zsh"]),
                ("shellcheck", fixtures["sh"]),
                ("shellcheck", fixtures["bash"]),
            )
            ran = 0
            for tool, fpath in checks:
                st, detail = run_opt_in_shell_syntax_check(tool, fpath)
                self._record(fpath.suffix.lstrip("."), f"lint_{tool}", detail, status=st)
                if st == "FAIL":
                    self.fail(f"External shell check {tool} failed on {fpath.name}: {detail}")
                if st == "PASS":
                    ran += 1
            if ran == 0:
                self.skipTest(
                    "GRIDLOCK_TEST_EXTERNAL_TOOLCHAINS=1 set, but no shell linters found on PATH"
                )


if __name__ == "__main__":
    unittest.main()
