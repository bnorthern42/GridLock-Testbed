"""Additional live test case mixin for
e2e/editor/test_gui_explorer_and_editor_safety.py.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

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
    get_state_names,
    GridLockSession,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
)
from e2e.editor.explorer_safety_helpers import (  # noqa: E402
    _editor_tab_bars,
    _find_breadcrumb_button,
    _find_editor_tab,
    _focus_editor_for_tab,
    _go_to_line,
    _invoke_menu,
    _open_file_in_editor,
    _xdo,
    generate_large_text_file,
    is_dirty_tab_label,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


class ExplorerSafetyExtraCasesMixin:
    """Additional live test cases mixed into TestGuiExplorerAndEditorSafetyLive."""

    def test_03_split_panes_and_jump_history(self) -> None:
        """Verify vertical/horizontal split panes and cross-file Back/Forward jump
        history.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-split-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            file_a = ws_dir / "jump_alpha.c"
            file_a.write_text(
                "int alpha_1(void) { return 1; }\nint alpha_2(void) { return 2; }\nint alpha_3(void) { return 3; }\n",
                encoding="utf-8",
            )
            file_b = ws_dir / "jump_beta.c"
            file_b.write_text(
                "int beta_1(void) { return 10; }\nint beta_2(void) { return 20; }\nint beta_3(void) { return 30; }\n",
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                # 1. Open two files, verify EditorBreadcrumbBar tracks active
                # file, and record jump history
                _open_file_in_editor(sess, file_a)
                _go_to_line(sess, 2)
                wait_for(
                    lambda: _find_breadcrumb_button(sess.frame, file_a.name) is not None,
                    timeout=4.0,
                    interval=0.1,
                    description=f"EditorBreadcrumbBar showing '{file_a.name}'",
                )
                _open_file_in_editor(sess, file_b)
                _go_to_line(sess, 3)
                wait_for(
                    lambda: _find_breadcrumb_button(sess.frame, file_b.name) is not None,
                    timeout=4.0,
                    interval=0.1,
                    description=f"EditorBreadcrumbBar updated to '{file_b.name}'",
                )

                # 2. Split Editor Right (horizontal) -> 2 visible editor tab
                # bars
                _invoke_menu(sess.frame, "View", "Split Editor Right")
                wait_for(
                    lambda: len(_editor_tab_bars(sess.frame)) >= 2,
                    timeout=4.0,
                    interval=0.1,
                    description="horizontal split pane active (2 editor tab bars)",
                )
                # Switch to vertical split (Split Editor Down)
                _invoke_menu(sess.frame, "View", "Split Editor Down")
                time.sleep(0.25)
                self.assertGreaterEqual(len(_editor_tab_bars(sess.frame)), 2)
                # Close Split
                _invoke_menu(sess.frame, "View", "Close Split")
                wait_for(
                    lambda: len(_editor_tab_bars(sess.frame)) == 1,
                    timeout=4.0,
                    interval=0.1,
                    description="secondary split pane closed",
                )
                self._rows.append(
                    {
                        "area": "Split Editor Panes",
                        "details": "Split Editor Right, Split Editor Down & Close Split verified",
                        "status": "PASS",
                    }
                )

                # 3. Verify View -> Navigate Back / Navigate Forward &
                # EditorBreadcrumbBar sync
                back_btn = find_first(sess.frame, role="button", name="Navigate Back", max_depth=6)
                fwd_btn = find_first(sess.frame, role="button", name="Navigate Forward", max_depth=6)
                self.assertIsNotNone(back_btn)
                self.assertIsNotNone(fwd_btn)

                _invoke_menu(sess.frame, "View", "Navigate Back")
                wait_for(
                    lambda: (
                        (t := _find_editor_tab(sess.frame, file_a.name)) is not None
                        and "selected" in get_state_names(t)
                        and _find_breadcrumb_button(sess.frame, file_a.name) is not None
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="View -> Navigate Back returned to jump_alpha.c with breadcrumb update",
                )
                _invoke_menu(sess.frame, "View", "Navigate Forward")
                wait_for(
                    lambda: (
                        (t := _find_editor_tab(sess.frame, file_b.name)) is not None
                        and "selected" in get_state_names(t)
                        and _find_breadcrumb_button(sess.frame, file_b.name) is not None
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="View -> Navigate Forward returned to jump_beta.c with breadcrumb update",
                )
                self._rows.append(
                    {
                        "area": "Breadcrumbs & View Nav",
                        "details": "EditorBreadcrumbBar + View -> Navigate Back/Forward cross-file sync verified",
                        "status": "PASS",
                    }
                )

                # 4. Keep Ctrl+O / Ctrl+I jump-history regression tracking
                # intact
                _focus_editor_for_tab(sess, wid, file_b.name)
                returned_alpha = False
                for _ in range(5):
                    _xdo("key", "ctrl+o")
                    time.sleep(0.25)
                    tab_a = _find_editor_tab(sess.frame, file_a.name)
                    if tab_a is not None and "selected" in get_state_names(tab_a):
                        returned_alpha = True
                        break
                if not returned_alpha:
                    self._rows.append(
                        {
                            "area": "Editor Jump History",
                            "details": "Ctrl+O shadowed by File->Open; toolbar </> only steps Disasm seekHistory",
                            "status": "FAIL",
                        }
                    )
                self.assertTrue(returned_alpha, "Expected Jump Back (Ctrl+O) to return to jump_alpha.c")

                returned_beta = False
                for _ in range(5):
                    _xdo("key", "ctrl+i")
                    time.sleep(0.25)
                    tab_b = _find_editor_tab(sess.frame, file_b.name)
                    if tab_b is not None and "selected" in get_state_names(tab_b):
                        returned_beta = True
                        break
                self.assertTrue(returned_beta, "Expected Jump Forward (Ctrl+I) to return to jump_beta.c")
                self._rows.append(
                    {
                        "area": "Editor Jump History",
                        "details": "Back (Ctrl+O) & Forward (Ctrl+I) cross-file jump history verified",
                        "status": "PASS",
                    }
                )

    def test_04_large_file_piecetable_scroll_edit_and_save(self) -> None:
        """Verify 5.6 MB / 100k-line read-only preview guard and 1.7 MB / 30k-line
        editable PieceTable save.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-large-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            # 100k lines (~5.6 MB) exercises GridLock's >2 MB safe read-only
            # preview guard
            preview_100k = generate_large_text_file(ws_dir, line_count=100000, filename="preview_100k.txt")
            # 30k lines (~1.7 MB, >512 KB LargeFileMode threshold and <=2 MB
            # editable limit) exercises full PieceTable editing
            editable_30k = generate_large_text_file(ws_dir, line_count=30000, filename="editable_30k.txt")

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                # 1. Open 5.6 MB / 100k-line file quickly without hanging;
                # confirm large-file read-only guard rejects edits and leaves disk untouched.
                orig_100k_size = preview_100k.stat().st_size
                t0_big = time.monotonic()
                _open_file_in_editor(sess, preview_100k, timeout=12.0)
                open_100k_sec = time.monotonic() - t0_big
                self.assertLess(open_100k_sec, 12.0, f"100k-line open took too long: {open_100k_sec:.2f}s")
                _focus_editor_for_tab(sess, wid, preview_100k.name)
                _xdo("type", "--delay", "15", "SHOULD_NOT_EDIT_100K")
                time.sleep(0.25)
                tab_100k = _find_editor_tab(sess.frame, preview_100k.name)
                self.assertIsNotNone(tab_100k)
                self.assertFalse(
                    is_dirty_tab_label(_safe_node_name(tab_100k)),
                    "100k-line large-file guard should keep preview_100k.txt read-only",
                )
                self.assertEqual(preview_100k.stat().st_size, orig_100k_size)
                _assert_frame_responsive(sess.frame)

                # 2. Open 1.7 MB / 30k-line Large-File PieceTable, jump near
                # end, edit, save, and verify full integrity
                t0_edit = time.monotonic()
                _open_file_in_editor(sess, editable_30k, timeout=12.0)
                open_30k_sec = time.monotonic() - t0_edit
                self.assertLess(open_30k_sec, 12.0, f"30k-line open took too long: {open_30k_sec:.2f}s")

                _go_to_line(sess, 29995)
                time.sleep(0.25)
                _focus_editor_for_tab(sess, wid, editable_30k.name)
                _xdo("key", "ctrl+End")
                time.sleep(0.1)
                _xdo("key", "Up")
                time.sleep(0.1)
                _xdo("key", "Home")
                time.sleep(0.1)
                _xdo("type", "--delay", "15", "END_EDIT_")
                wait_for(
                    lambda: (
                        (t := _find_editor_tab(sess.frame, editable_30k.name)) is not None
                        and is_dirty_tab_label(_safe_node_name(t))
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description="30k-line Large-File PieceTable marked dirty after END_EDIT_",
                )
                _invoke_menu(sess.frame, "File", "Save Source File")
                wait_for(
                    lambda: (
                        (t := _find_editor_tab(sess.frame, editable_30k.name)) is not None
                        and not is_dirty_tab_label(_safe_node_name(t))
                    ),
                    timeout=8.0,
                    interval=0.15,
                    description="30k-line file saved cleanly",
                )

                saved_lines = editable_30k.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(saved_lines), 30000)
                self.assertIn("LINE_000001_SENTINEL", saved_lines[0])
                self.assertIn("LINE_030000_SENTINEL", saved_lines[-1])
                tail_slice = "\n".join(saved_lines[29950:])
                self.assertIn("END_EDIT_", tail_slice, "Expected END_EDIT_ persisted near end of 30k-line file")
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "area": "PieceTable Large Files",
                        "details": f"5.6MB preview ({open_100k_sec:.2f}s) + 1.7MB/30k edit/save ({open_30k_sec:.2f}s) intact",
                        "status": "PASS",
                    }
                )
