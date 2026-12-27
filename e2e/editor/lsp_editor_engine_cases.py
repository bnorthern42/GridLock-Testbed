"""Live E2E mixin for InlineFindBar and Fold All + breakpoint auto-unfold.

Mixed into ``TestGuiLspAndEditorLive`` in ``e2e/editor/test_gui_lsp_and_editor.py``
to keep every Python file under ``e2e/`` at or below the 700-line headroom cap.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
)
from e2e.editor.explorer_safety_engine_cases import (  # noqa: E402
    write_trusted_workspace_config,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _find_editor_tab,
    _focus_editor_for_tab,
    _go_to_line,
    _invoke_menu,
    _xdo,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)

MATCH_COUNT_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")

FOLDED_DEBUG_C_SOURCE = """\
#include <stdio.h>

int compute_folded(int a, int b) {
    int x_val = a * 10;
    int y_val = b + 7;
    int acc = 0;
    acc += x_val;
    acc += y_val;
    int mid = acc + 3;
    acc += mid;
    acc += 1;
    acc += 2;
    return acc;
}

int main(void) {
    int res = compute_folded(4, 5);
    printf("folded_res=%d\\n", res);
    return 0;
}
"""


def parse_inline_find_match_count(label_text: str) -> tuple[int, int] | None:
    """Parse ``"cur/total"`` from InlineFindBar's match counter label."""
    m = MATCH_COUNT_RE.match((label_text or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def write_folding_and_inline_vars_c_fixture(ws_dir: Path) -> tuple[Path, Path]:
    """Write and compile a disposable C helper with a multi-line foldable function.

    Args:
        ws_dir: Temporary workspace directory.

    Returns:
        Tuple ``(source_path, binary_path)``.
    """
    ws_dir.mkdir(parents=True, exist_ok=True)
    src = ws_dir / "folded_helper.c"
    exe = ws_dir / "folded_helper"
    src.write_text(FOLDED_DEBUG_C_SOURCE, encoding="utf-8")
    cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        raise RuntimeError("No C compiler (gcc/cc/clang) available on PATH")
    res = subprocess.run(
        [cc, "-g", "-O0", "-std=c17", str(src), "-o", str(exe)],
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )
    if res.returncode != 0 or not exe.is_file():
        raise RuntimeError(f"Failed to compile folded_helper.c: {res.stderr}")
    return src, exe


def _add_breakpoint_via_dock(frame: Any, spec: str) -> None:
    """Switch to DEBUG perspective and add a breakpoint via the Breakpoints dock."""
    tb = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    if tb is None:
        raise AssertionError("Main Toolbar not found")
    debug_chk = find_first(tb, role="check box", name="DEBUG", max_depth=2)
    if debug_chk is None:
        raise AssertionError("Main Toolbar missing DEBUG perspective toggle")
    if not is_checked(debug_chk):
        invoke_action(debug_chk, "Press")
        time.sleep(0.4)
    bp_tab = find_first(frame, role="page tab", name="Breakpoints", max_depth=12)
    if bp_tab is not None:
        invoke_action(bp_tab)
        time.sleep(0.2)
    bp_edit = wait_for(
        lambda: find_first(frame, role="text", name="Function breakpoint symbol", max_depth=14),
        timeout=5.0,
        interval=0.1,
        description="Breakpoints dock 'Function breakpoint symbol' edit",
    )
    add_btn = wait_for(
        lambda: find_first(frame, role="button", name="+ Add", max_depth=14),
        timeout=5.0,
        interval=0.1,
        description="Breakpoints dock '+ Add' button",
    )
    set_text(bp_edit, spec)
    time.sleep(0.1)
    invoke_action(add_btn, "Press")
    time.sleep(0.3)


def _read_cursor_line(session: GridLockSession) -> int:
    """Read active editor cursor line via Edit -> Go to Line... spin box."""
    from e2e.editor.test_gui_lsp_and_editor import _read_current_line_via_go_to_line

    return _read_current_line_via_go_to_line(session)


class LspEditorEngineCasesMixin:
    """Mixin adding InlineFindBar, folding/auto-unfold, and overlay live tests."""

    def test_05_inline_find_bar_search_replace_and_select_all_matches(self: Any) -> None:
        """Exercise InlineFindBar (Ctrl+F / Ctrl+H) search, Replace All, and
        Select All Matches multi-cursor edit, asserting edited disk contents.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required for Ctrl+F / Ctrl+H / multi-cursor typing")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-findbar-e2e-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                ws_dir.mkdir(parents=True, exist_ok=True)
                write_trusted_workspace_config(cfg_dir, ws_dir)
                src = ws_dir / "find_replace.c"
                src.write_text(
                    "int demo(void) {\n"
                    "    int alpha_tok = 1;\n"
                    "    int x = alpha_tok + beta_tok;\n"
                    "    int y = alpha_tok + beta_tok;\n"
                    "    return x + y;\n"
                    "}\n",
                    encoding="utf-8",
                )

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=str(src),
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    assert sess.pid is not None
                    wid = _find_x11_window_id(sess.pid)
                    self.assertIsNotNone(wid)
                    assert wid is not None
                    _resize_x11_window(wid, 1440, 900)
                    wait_for(
                        lambda: _find_editor_tab(sess.frame, src.name) is not None,
                        timeout=8.0,
                        interval=0.1,
                        description="find_replace.c tab mounted",
                    )
                    _focus_editor_for_tab(sess, wid, src.name)

                    # 1. Open InlineFindBar via Ctrl+F and verify match count 1/3.
                    _xdo("key", "--clearmodifiers", "ctrl+f")
                    find_edit = wait_for(
                        lambda: next(
                            (
                                e
                                for e in find_all(sess.frame, role="text", max_depth=14)
                                if "showing" in get_state_names(e)
                                and "focused" in get_state_names(e)
                            ),
                            None,
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="InlineFindBar find text edit focused",
                    )
                    set_text(find_edit, "alpha_tok")
                    counts = wait_for(
                        lambda: next(
                            (
                                parsed
                                for lbl in find_all(sess.frame, role="label", max_depth=14)
                                if "showing" in get_state_names(lbl)
                                and (parsed := parse_inline_find_match_count(_safe_node_name(lbl))) is not None
                                and parsed[1] == 3
                            ),
                            None,
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="InlineFindBar match label showing */3 for alpha_tok",
                    )
                    self.assertEqual(counts[1], 3)

                    next_btn = find_first(sess.frame, role="button", name="Next", max_depth=14)
                    self.assertIsNotNone(next_btn)
                    invoke_action(next_btn, "Press")
                    time.sleep(0.15)

                    # 2. Expand Replace row via Toggle Replace button (Ctrl+H) and Replace All.
                    toggle_rep = find_first(sess.frame, name="Toggle Replace", max_depth=14)
                    self.assertIsNotNone(toggle_rep, "InlineFindBar missing Toggle Replace button")
                    if not is_checked(toggle_rep):
                        invoke_action(toggle_rep)
                    rep_all_btn = wait_for(
                        lambda: (
                            b
                            if (b := find_first(sess.frame, role="button", name="Replace All", max_depth=14))
                            is not None
                            and "showing" in get_state_names(b)
                            else None
                        ),
                        timeout=4.0,
                        interval=0.1,
                        description="InlineFindBar Replace All button showing",
                    )
                    showing_edits = [
                        e
                        for e in find_all(sess.frame, role="text", max_depth=14)
                        if "showing" in get_state_names(e)
                        and "editable" in get_state_names(e)
                        and "multi-line" not in get_state_names(e)
                        and e != find_edit
                    ]
                    self.assertTrue(showing_edits, "InlineFindBar replace edit not found")
                    rep_edit = showing_edits[-1]
                    set_text(rep_edit, "gamma_tok")
                    time.sleep(0.1)
                    invoke_action(rep_all_btn, "Press")
                    time.sleep(0.25)

                    _invoke_menu(sess.frame, "File", "Save Source File")
                    wait_for(
                        lambda: (
                            (txt := src.read_text(encoding="utf-8")).count("gamma_tok") == 3
                            and "alpha_tok" not in txt
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Replace All persisted 3 gamma_tok replacements on disk",
                    )

                    # 3. Search beta_tok, click All (Select All Matches), type DELTA_MULTI, save.
                    set_text(find_edit, "beta_tok")
                    wait_for(
                        lambda: any(
                            (parsed := parse_inline_find_match_count(_safe_node_name(lbl))) is not None
                            and parsed[1] == 2
                            for lbl in find_all(sess.frame, role="label", max_depth=14)
                            if "showing" in get_state_names(lbl)
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="InlineFindBar showing */2 matches for beta_tok",
                    )
                    all_btn = find_first(sess.frame, role="button", name="All", max_depth=14)
                    self.assertIsNotNone(all_btn, "InlineFindBar missing 'All' (Select All Matches) button")
                    invoke_action(all_btn, "Press")
                    time.sleep(0.2)
                    # Press Escape to close InlineFindBar and return keyboard focus to SourceCodeView
                    # while preserving the multi-cursor SelectionSet created by Select All Matches.
                    _xdo("key", "Escape")
                    time.sleep(0.2)
                    _xdo("type", "--delay", "20", "DELTA_MULTI")
                    time.sleep(0.25)

                    _invoke_menu(sess.frame, "File", "Save Source File")
                    wait_for(
                        lambda: (
                            (txt := src.read_text(encoding="utf-8")).count("DELTA_MULTI") == 2
                            and "beta_tok" not in txt
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Select All Matches multi-cursor edit persisted 2 DELTA_MULTI tokens",
                    )
                    _assert_frame_responsive(sess.frame)
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa

    def test_06_fold_all_and_breakpoint_auto_unfold(self: Any) -> None:
        """Verify Fold All collapses a multi-line function and hitting a
        breakpoint inside it auto-unfolds the function cleanly.
        """
        if not shutil.which("xdotool") or not shutil.which("import"):
            self.skipTest("xdotool and ImageMagick import are required for Fold All checks")
        if not shutil.which("gdb"):
            self.skipTest("gdb is required for breakpoint auto-unfold check")
        try:
            import PIL  # type: ignore[import-not-found]  # noqa: F401
        except ImportError:
            self.skipTest("Pillow is required for Fold All visual verification")

        from e2e.editor.explorer_safety_helpers import _open_file_in_editor
        from e2e.editor.lsp_editor_overlay_cases import (
            _capture_crop_png,
            compute_image_diff_ratio,
        )
        from e2e.editor.lsp_full_helpers import _execute_palette_command

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-fold-e2e-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                write_trusted_workspace_config(cfg_dir, ws_dir)
                src, exe = write_folding_and_inline_vars_c_fixture(ws_dir)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=str(exe),
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as sess:
                    assert sess.pid is not None
                    wid = _find_x11_window_id(sess.pid)
                    self.assertIsNotNone(wid)
                    assert wid is not None
                    _resize_x11_window(wid, 1440, 900)
                    _open_file_in_editor(sess, src, timeout=8.0)

                    ed_crop = (360, 140, 920, 440)

                    # 1. Switch to DEBUG perspective and add breakpoint at line 9 via Breakpoints dock
                    # (never pressing F9, which collides with KDE Overview / hot corner).
                    _add_breakpoint_via_dock(sess.frame, f"{src.name}:9")

                    # 2. Move to line 3, capture unfolded editor, invoke Editor: Fold All via
                    # Command Palette, and assert rendered editor pixels change (body collapsed).
                    _go_to_line(sess, 3)
                    time.sleep(0.3)
                    png_unfolded = _capture_crop_png(wid, ed_crop)
                    _execute_palette_command(sess, wid, "Editor: Fold All")
                    fold_diff = wait_for(
                        lambda: (
                            d
                            if (d := compute_image_diff_ratio(png_unfolded, _capture_crop_png(wid, ed_crop))) > 0.005
                            else None
                        ),
                        timeout=5.0,
                        interval=0.25,
                        description="Fold All visually collapsed compute_folded body lines",
                    )
                    self.assertGreater(fold_diff, 0.005)
                    png_folded = _capture_crop_png(wid, ed_crop)

                    # 3. Click Run -> breakpoint hits line 9 inside compute_folded and auto-unfolds!
                    tb = find_first(sess.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    self.assertIsNotNone(run_btn)
                    invoke_action(run_btn, "Press")

                    try:
                        wait_for(
                            lambda: _read_cursor_line(sess) == 9,
                            timeout=12.0,
                            interval=0.35,
                            description="Debugger stopped at folded line 9",
                        )
                        time.sleep(0.35)
                        unfold_diff = compute_image_diff_ratio(png_folded, _capture_crop_png(wid, ed_crop))
                        self.assertGreater(
                            unfold_diff,
                            0.005,
                            f"Expected breakpoint stop at line 9 to auto-unfold compute_folded (diff={unfold_diff:.5f})",
                        )
                    finally:
                        stop_btn = find_first(tb, role="button", name="Stop Session", max_depth=2)
                        if stop_btn is not None and is_enabled(stop_btn):
                            invoke_action(stop_btn, "Press")
                            time.sleep(0.4)
                    _assert_frame_responsive(sess.frame)
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa
