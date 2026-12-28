"""Live pyatspi GUI tests for Vim modal editing, Emacs chords, Which-Key leader
popup, and multi-cursor atomic undo/redo.
"""

from __future__ import annotations

import os
import shutil
import subprocess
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
    find_all,
    find_first,
    get_state_names,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.editor.modal_advanced_cases import ModalAdvancedCasesMixin  # noqa: E402, F401
from e2e.editor.modal_advanced_helpers import (  # noqa: E402, F401
    DEFAULT_SEVEN_WIRED_CHORDS,
    validate_keybindings_config,
    verify_emacs_advanced_disk_state,
    verify_vim_advanced_disk_state,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


def write_modal_config(
    config_dir: str | Path,
    vim_mode: bool = False,
    emacs_mode: bool = False,
    leader_key: str = "Space",
    which_key_delay_ms: int = 150,
) -> Path:
    """Write a canonical schema_version = 1 config.toml configuring modal
    input_mode and which-key settings.
    """
    cfg_root = Path(config_dir).resolve()
    cfg_root.mkdir(parents=True, exist_ok=True)
    if vim_mode:
        input_mode = "vim"
    elif emacs_mode:
        input_mode = "emacs"
    else:
        input_mode = "default"

    safe_leader = str(leader_key or "Space").replace('"', "").strip() or "Space"
    delay = max(50, int(which_key_delay_ms))
    toml_text = (
        "schema_version = 1\n\n"
        "[editor]\n"
        f'input_mode = "{input_mode}"\n'
        f'leader_key = "{safe_leader}"\n'
        f"which_key_delay_ms = {delay}\n"
    )
    out_path = cfg_root / "config.toml"
    out_path.write_text(toml_text, encoding="utf-8")
    return out_path


def verify_batch_edit_and_undo(
    before_lines: Sequence[str],
    after_lines: Sequence[str],
    undone_lines: Sequence[str],
    marker: str,
    *,
    redone_lines: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Assert multi-line batch insertion/replacement hit every line and Undo/Redo
    act atomically.
    """
    before = [str(ln) for ln in before_lines]
    after = [str(ln) for ln in after_lines]
    undone = [str(ln) for ln in undone_lines]
    tok = str(marker or "")
    if not before:
        raise AssertionError("before_lines must not be empty")
    if len(after) != len(before):
        raise AssertionError(f"Line count changed during batch edit: before={len(before)} after={len(after)}")

    updated_count = sum(1 for ln in after if tok in ln)
    if updated_count != len(before):
        raise AssertionError(
            f"Expected all {len(before)} lines to contain {tok!r}, only {updated_count} matched (after={after})"
        )
    if undone != before:
        raise AssertionError(
            f"Single Undo did not revert all lines atomically (expected={before}, got={undone})"
        )

    atomic_redo = False
    if redone_lines is not None:
        redone = [str(ln) for ln in redone_lines]
        if redone != after:
            raise AssertionError(
                f"Single Redo did not reapply all lines atomically (expected={after}, got={redone})"
            )
        atomic_redo = True

    return {
        "updated_lines": updated_count,
        "atomic_undo": True,
        "atomic_redo": atomic_redo,
    }


def format_modal_report(rows: Sequence[dict[str, Any]]) -> str:
    """Render an aligned coverage summary table: feature | mode | verified |
    status.
    """
    cols = ("feature", "mode", "verified", "status")
    widths = {
        c: max(len(c), max((len(str(r.get(c, "-"))) for r in rows), default=len(c)))
        for c in cols
    }
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _xdo(*args: str) -> None:
    xdo = shutil.which("xdotool")
    if not xdo:
        raise RuntimeError("xdotool not installed")
    subprocess.run([xdo, *args], capture_output=True, text=True, shell=False, timeout=8, check=False)


def _x11_window_ids(pid: int) -> list[str]:
    xdo = shutil.which("xdotool")
    if not xdo:
        return []
    proc = subprocess.run(
        [xdo, "search", "--pid", str(pid)],
        capture_output=True,
        text=True,
        shell=False,
        timeout=5,
        check=False,
    )
    if proc.returncode != 0:
        return []
    return [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]


def _visible_app_popups(app: Any, main_frame: Any) -> list[Any]:
    """Return visible top-level children of app other than the main window frame."""
    popups: list[Any] = []
    for i in range(app.childCount):
        try:
            child = app.getChildAtIndex(i)
        except Exception:
            continue
        if child is None or child == main_frame:
            continue
        if "showing" in get_state_names(child):
            popups.append(child)
    return popups


def _read_status_bar_texts(frame: Any) -> list[str]:
    sb = find_first(frame, role="status bar", max_depth=3)
    if sb is None:
        return []
    return [_safe_node_name(n).strip() for n in find_all(sb, max_depth=3) if _safe_node_name(n).strip()]


def _open_file_in_editor(session: GridLockSession, file_path: Path) -> None:
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "File",
        "Open Source File...",
        title_contains="Open",
        timeout=6.0,
        retries=2,
    )
    try:
        edits = find_all(dlg, role="text", max_depth=8)
        if not edits:
            raise AssertionError("Open Source File dialog missing text input")
        fedit = next((e for e in edits if "focused" in get_state_names(e)), edits[0])
        set_text(fedit, str(file_path))
        open_btn = wait_for(
            lambda: (
                b
                if (b := find_first(dlg, role="button", name="Open", max_depth=8)) is not None and is_enabled(b)
                else None
            ),
            timeout=3.0,
            interval=0.05,
            description="Open button enabled",
        )
        invoke_action(open_btn, "Press")
        wait_for(
            lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
            timeout=5.0,
            interval=0.1,
            description="Open Source File dialog closed",
        )
    finally:
        _finish_helper(helper)
    wait_for(
        lambda: any(
            file_path.name.lower() in _safe_node_name(t).lower()
            for t in find_all(session.frame, role="page tab", max_depth=10)
        ),
        timeout=5.0,
        interval=0.1,
        description=f"editor tab '{file_path.name}' opened",
    )


def _find_editor_widget(frame: Any) -> Any | None:
    """Locate the main multi-line source editor widget inside the frame."""
    best = None
    best_area = 0
    for node in find_all(frame, role="text", max_depth=12):
        states = get_state_names(node)
        if "showing" not in states or "editable" not in states:
            continue
        try:
            ext = node.queryComponent().getExtents(0)
        except Exception:
            continue
        if ext.width >= 200 and ext.height >= 120:
            area = int(ext.width) * int(ext.height)
            if area > best_area:
                best_area = area
                best = node
    return best


def _focus_editor_canvas(session: GridLockSession, wid: str) -> None:
    _xdo("windowactivate", wid)
    time.sleep(0.1)
    editor = _find_editor_widget(session.frame)
    if editor is not None:
        try:
            editor.queryComponent().grabFocus()
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
        try:
            ext = editor.queryComponent().getExtents(0)
            cx = int(ext.x) + max(20, min(120, int(ext.width) // 2))
            cy = int(ext.y) + max(20, min(80, int(ext.height) // 2))
            _xdo("mousemove", str(cx), str(cy), "click", "1")
            time.sleep(0.2)
            return
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
            pass
    fext = session.frame.queryComponent().getExtents(0)
    _xdo("mousemove", str(int(fext.x) + 640), str(int(fext.y) + 260), "click", "1")
    time.sleep(0.2)


def _invoke_menu(frame: Any, top_menu: str, item_name: str) -> None:
    mb = find_first(frame, role="menu bar", max_depth=3)
    if mb is None:
        raise AssertionError("Menu bar not found")
    menu = find_first(mb, role="menu item", name=top_menu, max_depth=2)
    if menu is None:
        raise AssertionError(f"Top menu '{top_menu}' not found")
    act = find_first(menu, role="menu item", name=item_name, max_depth=5)
    if act is None:
        raise AssertionError(f"Menu item '{top_menu} -> {item_name}' not found")
    invoke_action(act)


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    if not os.environ.get("DISPLAY") or not shutil.which("xdotool"):
        return False, "DISPLAY and xdotool are required for modal/multi-cursor keystroke verification"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiModalAndMulticursorLive(
    ModalAdvancedCasesMixin, unittest.TestCase
):
    """Live AT-SPI2 + X11 keystroke tests for Vim, Which-Key, Emacs, and
    multi-cursor atomic undo/redo.
    """

    _prev_qpa: str | None = None
    _rows: list[dict[str, Any]] = []

    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        cls._rows = []

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa
        if cls._rows:
            print(f"\n[modal_multicursor] Coverage Summary:\n{format_modal_report(cls._rows)}\n", flush=True)

    def test_01_vim_modal_editing_and_which_key(self) -> None:
        """Verify Vim NORMAL/INSERT transitions, Space Which-Key popup, j/w/x/dd,
        and u/Ctrl+R.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-vim-e2e-") as tmp:
            tmp_path = Path(tmp)
            vim_cfg = tmp_path / "vim_cfg"
            vim_ws = tmp_path / "vim_ws"
            vim_ws.mkdir(parents=True, exist_ok=True)
            write_modal_config(
                vim_cfg,
                vim_mode=True,
                emacs_mode=False,
                leader_key="Space",
                which_key_delay_ms=150,
            )
            vim_file = vim_ws / "vim_sample.txt"
            vim_file.write_text("alpha one\nbeta two\ngamma three\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=vim_ws,
                extra_args=["--config-dir", str(vim_cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid, "X11 window ID not found for Vim session")
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, vim_file)
                _focus_editor_canvas(sess, wid)

                wait_for(
                    lambda: any("NORMAL" in t for t in _read_status_bar_texts(sess.frame)),
                    timeout=4.0,
                    interval=0.1,
                    description="Vim NORMAL mode indicator in status bar",
                )

                # Leader Space -> WhatKeyPopup appears & dismisses on Escape
                base_popups = len(_visible_app_popups(sess.app, sess.frame))
                _xdo("key", "space")
                popup_seen = wait_for(
                    lambda: len(_visible_app_popups(sess.app, sess.frame)) > base_popups,
                    timeout=3.0,
                    interval=0.05,
                    description="Which-Key popup visible after Space leader",
                )
                self.assertTrue(popup_seen)
                _xdo("key", "Escape")
                wait_for(
                    lambda: len(_visible_app_popups(sess.app, sess.frame)) <= base_popups,
                    timeout=3.0,
                    interval=0.05,
                    description="Which-Key popup dismissed on Escape",
                )
                self._rows.append(
                    {
                        "feature": "Which-Key Leader Popup",
                        "mode": "vim (Space, 150ms)",
                        "verified": "Popup rendered on Space & dismissed on Escape",
                        "status": "PASS",
                    }
                )

                # Normal -> Insert ('i'), type 'VIM_', Escape back to Normal
                _xdo("key", "g")
                _xdo("key", "g")
                time.sleep(0.1)
                _xdo("key", "i")
                wait_for(
                    lambda: any("INSERT" in t for t in _read_status_bar_texts(sess.frame)),
                    timeout=3.0,
                    interval=0.05,
                    description="Vim INSERT mode indicator",
                )
                _xdo("type", "--delay", "15", "VIM_")
                _xdo("key", "Escape")
                wait_for(
                    lambda: any("NORMAL" in t for t in _read_status_bar_texts(sess.frame)),
                    timeout=3.0,
                    interval=0.05,
                    description="Vim NORMAL mode restored after Escape",
                )
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.25)
                after_insert = vim_file.read_text(encoding="utf-8")
                self.assertIn("VIM_alpha one", after_insert)

                # Re-focus editor; exercise motion (j, w) + char delete (x),
                # saving & asserting BEFORE dd
                _focus_editor_canvas(sess, wid)
                _xdo("key", "g")
                _xdo("key", "g")
                _xdo("key", "j")
                _xdo("key", "w")
                _xdo("key", "x")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.25)
                after_wx = vim_file.read_text(encoding="utf-8").splitlines()
                self.assertEqual(
                    after_wx,
                    ["VIM_alpha one", "beta wo", "gamma three"],
                    f"Expected j/w/x to delete 't' from 'beta two' -> 'beta wo', got: {after_wx}",
                )

                # Now exercise line delete (dd) and undo/redo (u, Ctrl+R)
                _focus_editor_canvas(sess, wid)
                _xdo("key", "g")
                _xdo("key", "g")
                _xdo("key", "j")
                _xdo("key", "d")
                _xdo("key", "d")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.25)
                after_dd = vim_file.read_text(encoding="utf-8").splitlines()
                self.assertEqual(
                    len(after_dd),
                    2,
                    f"Expected dd to delete second line (3 -> 2 lines), got: {after_dd}",
                )

                _focus_editor_canvas(sess, wid)
                _xdo("key", "u")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.25)
                after_u = vim_file.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(after_u), 3, f"Expected Vim 'u' to restore deleted line, got: {after_u}")

                _focus_editor_canvas(sess, wid)
                _xdo("key", "ctrl+r")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.25)
                after_redo = vim_file.read_text(encoding="utf-8").splitlines()
                self.assertEqual(
                    len(after_redo),
                    2,
                    f"Expected Vim Ctrl+R to reapply dd, got: {after_redo}",
                )
                self._rows.append(
                    {
                        "feature": "Vim Modal Editing",
                        "mode": "vim",
                        "verified": "NORMAL->INSERT->NORMAL, VIM_ typed, j/w/x/dd, u & Ctrl+R",
                        "status": "PASS",
                    }
                )

    def test_02_emacs_mode_chords(self) -> None:
        """Verify Emacs Ctrl+E, Ctrl+A, Ctrl+K (kill-line), and Ctrl+Y (yank)
        editing chords.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-emacs-e2e-") as tmp:
            tmp_path = Path(tmp)
            emacs_cfg = tmp_path / "emacs_cfg"
            emacs_ws = tmp_path / "emacs_ws"
            emacs_ws.mkdir(parents=True, exist_ok=True)
            write_modal_config(
                emacs_cfg,
                vim_mode=False,
                emacs_mode=True,
                leader_key="Space",
                which_key_delay_ms=150,
            )
            emacs_file = emacs_ws / "emacs_sample.txt"
            emacs_file.write_text("first line\nsecond line\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=emacs_ws,
                extra_args=["--config-dir", str(emacs_cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, emacs_file)
                _focus_editor_canvas(sess, wid)

                _xdo("key", "ctrl+Home")
                time.sleep(0.1)
                _xdo("key", "ctrl+e")
                time.sleep(0.1)
                _xdo("type", "--delay", "15", "_END")
                time.sleep(0.1)
                _xdo("key", "ctrl+a")
                time.sleep(0.1)
                _xdo("key", "ctrl+k")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.25)
                after_kill = emacs_file.read_text(encoding="utf-8")
                if "first line_END" in after_kill:
                    self._rows.append(
                        {
                            "feature": "Emacs Chords",
                            "mode": "emacs",
                            "verified": "Ctrl+E worked; Ctrl+A/Ctrl+K shadowed before EmacsInputHandler",
                            "status": "FAIL",
                        }
                    )
                self.assertNotIn("first line_END", after_kill, f"Expected Ctrl+K to kill line, got {after_kill!r}")

                _focus_editor_canvas(sess, wid)
                _xdo("key", "ctrl+y")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.25)
                after_yank = emacs_file.read_text(encoding="utf-8")
                self.assertIn("first line_END", after_yank, f"Expected Ctrl+Y to yank line, got {after_yank!r}")
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "feature": "Emacs Chords",
                        "mode": "emacs",
                        "verified": "Ctrl+E, _END, Ctrl+A, Ctrl+K kill & Ctrl+Y yank verified",
                        "status": "PASS",
                    }
                )

    def test_03_multicursor_batch_edit_and_atomic_undo_redo(self) -> None:
        """Verify Ctrl+D multi-cursor batch replacement across 3 lines plus atomic
        Undo and Redo.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-mc-e2e-") as tmp:
            tmp_path = Path(tmp)
            mc_cfg = tmp_path / "mc_cfg"
            mc_ws = tmp_path / "mc_ws"
            mc_ws.mkdir(parents=True, exist_ok=True)
            write_modal_config(mc_cfg, vim_mode=False, emacs_mode=False)
            before_lines = ["alpha FOO_TOKEN 1", "beta FOO_TOKEN 2", "gamma FOO_TOKEN 3"]
            mc_file = mc_ws / "mc_sample.txt"
            mc_file.write_text("\n".join(before_lines) + "\n", encoding="utf-8")

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=mc_ws,
                extra_args=["--config-dir", str(mc_cfg)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as sess:
                wid = _find_x11_window_id(sess.pid)
                self.assertIsNotNone(wid)
                assert wid is not None
                _resize_x11_window(wid, 1440, 900)
                time.sleep(0.25)

                _open_file_in_editor(sess, mc_file)
                _focus_editor_canvas(sess, wid)

                _xdo("key", "ctrl+Home")
                time.sleep(0.1)
                for _ in range(7):
                    _xdo("key", "Right")
                time.sleep(0.1)
                for _ in range(3):
                    _xdo("key", "ctrl+d")
                    time.sleep(0.1)
                _xdo("type", "--delay", "15", "BAR_EDIT")
                time.sleep(0.15)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.25)
                after_lines = mc_file.read_text(encoding="utf-8").splitlines()

                _invoke_menu(sess.frame, "Edit", "Undo")
                time.sleep(0.2)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.25)
                undone_lines = mc_file.read_text(encoding="utf-8").splitlines()

                _invoke_menu(sess.frame, "Edit", "Redo")
                time.sleep(0.2)
                _invoke_menu(sess.frame, "File", "Save Source File")
                time.sleep(0.25)
                redone_lines = mc_file.read_text(encoding="utf-8").splitlines()

                mc_res = verify_batch_edit_and_undo(
                    before_lines,
                    after_lines,
                    undone_lines,
                    "BAR_EDIT",
                    redone_lines=redone_lines,
                )
                self.assertEqual(mc_res["updated_lines"], 3)
                self.assertTrue(mc_res["atomic_undo"])
                self.assertTrue(mc_res["atomic_redo"])
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "feature": "Multi-Cursor Batch + Atomic Undo/Redo",
                        "mode": "default (Ctrl+D)",
                        "verified": "3/3 lines replaced, undone & redone atomically",
                        "status": "PASS",
                    }
                )


if __name__ == "__main__":
    unittest.main()
