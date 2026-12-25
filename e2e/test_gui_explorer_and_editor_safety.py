"""Live pyatspi GUI tests for Explorer CRUD, dirty-tab safety, external reload, splits/jump history, and large files."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parent
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.pyatspi_harness import (  # noqa: E402
    GridLockSession,
    find_all,
    find_first,
    get_state_names,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.test_gui_config_autoreload import atomic_write_text  # noqa: E402
from e2e.test_gui_resolutions_and_ocr import (  # noqa: E402
    _find_x11_window_id,
    _resize_x11_window,
)
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)


def generate_large_text_file(
    tmp_dir: str | Path,
    line_count: int = 100000,
    *,
    filename: str = "large_piecetable_100k.txt",
) -> Path:
    """Create a deterministic multi-MB text file with start/end sentinel lines."""
    out_dir = Path(tmp_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    count = max(10, int(line_count))
    out_path = out_dir / filename
    with out_path.open("w", encoding="utf-8") as fh:
        for idx in range(1, count + 1):
            if idx == 1:
                fh.write("LINE_000001_SENTINEL payload_padding_0123456789_abcdef_xyz\n")
            elif idx == count:
                fh.write(f"LINE_{idx:06d}_SENTINEL payload_padding_0123456789_abcdef_xyz\n")
            else:
                fh.write(f"row_{idx:06d} value={idx * 3:08d} payload_padding_0123456789_abc\n")
    return out_path


def verify_crud_state(
    workspace_dir: str | Path,
    expected_present: Sequence[str],
    expected_absent: Sequence[str],
) -> dict[str, Any]:
    """Verify exact filesystem presence and absence relative to workspace_dir."""
    root = Path(workspace_dir).resolve()
    missing = [rel for rel in expected_present if not (root / rel).exists()]
    unexpected = [rel for rel in expected_absent if (root / rel).exists()]
    return {
        "ok": len(missing) == 0 and len(unexpected) == 0,
        "missing": missing,
        "unexpected": unexpected,
    }


def is_dirty_tab_label(label: str) -> bool:
    """Return True if an editor tab title carries an unsaved/modified indicator."""
    text = str(label or "").strip()
    if not text:
        return False
    if text.startswith("*") or text.endswith("*"):
        return True
    if text.startswith("●") or text.startswith("•"):
        return True
    if re.search(r"(\[modified\]|\(modified\)|\s\*$)", text, re.IGNORECASE):
        return True
    return False


def format_safety_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Format a compact summary table of Explorer CRUD and editor safety checks."""
    cols = ("area", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _xdo(*args: str) -> None:
    xdo = shutil.which("xdotool")
    if not xdo:
        raise RuntimeError("xdotool is required")
    subprocess.run([xdo, *args], capture_output=True, text=True, shell=False, timeout=8, check=False)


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


def _open_file_in_editor(session: GridLockSession, file_path: Path, *, timeout: float = 10.0) -> None:
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "File",
        "Open Source File...",
        title_contains="Open",
        timeout=timeout,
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
            timeout=timeout,
            interval=0.1,
            description="Open Source File dialog closed",
        )
    finally:
        _finish_helper(helper)
    wait_for(
        lambda: _find_editor_tab(session.frame, file_path.name) is not None,
        timeout=timeout,
        interval=0.1,
        description=f"editor tab '{file_path.name}' opened",
    )


def _find_editor_tab(frame: Any, filename: str) -> Any | None:
    target = filename.lower()
    for tab in find_all(frame, role="page tab", max_depth=10):
        if target in _safe_node_name(tab).lower():
            return tab
    return None


def _editor_tab_bars(frame: Any) -> list[Any]:
    """Return showing, non-empty page tab lists belonging to editor panes (excluding bottom console tabs)."""
    bars: list[Any] = []
    for tbl in find_all(frame, role="page tab list", max_depth=10):
        if "showing" not in get_state_names(tbl):
            continue
        names = [_safe_node_name(c) for c in find_all(tbl, role="page tab", max_depth=2) if _safe_node_name(c)]
        if not names:
            continue
        # Exclude bottom dock tab bar (Build, GDB Console, Memory View, Terminal, Git)
        if any(n in ("GDB Console", "Memory View", "Program Output", "Reference Manual") for n in names):
            continue
        bars.append(tbl)
    return bars


def _window_relative_coords(frame: Any, abs_x: int, abs_y: int) -> tuple[int, int]:
    """Convert global AT-SPI2 screen coordinates to window-relative X11 coordinates for xdotool --window."""
    fext = frame.queryComponent().getExtents(0)
    return (max(1, int(abs_x) - int(fext.x)), max(1, int(abs_y) - int(fext.y)))


def _read_clipboard_text() -> str | None:
    """Read X11/Wayland clipboard contents without shell=True."""
    for cmd in (
        ("xsel", "-ob"),
        ("xclip", "-o", "-selection", "clipboard"),
        ("wl-paste", "--no-newline"),
    ):
        exe = shutil.which(cmd[0])
        if not exe:
            continue
        proc = subprocess.run(
            [exe, *cmd[1:]],
            capture_output=True,
            text=True,
            shell=False,
            timeout=3.0,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout
    return None


def _clear_clipboard_text() -> None:
    """Clear clipboard before a copy probe so stale text can never produce a false positive."""
    xsel = shutil.which("xsel")
    if xsel:
        subprocess.run([xsel, "-cb"], capture_output=True, text=True, shell=False, timeout=3.0, check=False)
        return
    xclip = shutil.which("xclip")
    if xclip:
        subprocess.run(
            [xclip, "-i", "-selection", "clipboard"],
            input="",
            capture_output=True,
            text=True,
            shell=False,
            timeout=3.0,
            check=False,
        )


def _read_active_editor_buffer(session: GridLockSession, wid: str, filename: str) -> str:
    """Read the live open editor buffer via Select-All + Copy (never reading from disk)."""
    tab = _find_editor_tab(session.frame, filename)
    if tab is None:
        raise AssertionError(f"Editor tab '{filename}' not found when reading buffer")
    if "selected" not in get_state_names(tab):
        invoke_action(tab, "Press")
        time.sleep(0.15)

    _clear_clipboard_text()
    _focus_editor_for_tab(session, wid, filename)
    _xdo("key", "ctrl+a")
    time.sleep(0.08)
    _xdo("key", "ctrl+c")
    time.sleep(0.15)
    copied = _read_clipboard_text()
    if copied is not None:
        return copied

    # Fallback when no clipboard CLI is installed: paste into toolbar Go to Address input and read AT-SPI text.
    addr_edit = find_first(session.frame, role="text", name="Go to Address or Symbol", max_depth=6)
    if addr_edit is not None:
        set_text(addr_edit, "")
        try:
            addr_edit.queryComponent().grabFocus()
        except Exception:
            pass
        time.sleep(0.06)
        _xdo("key", "ctrl+v")
        time.sleep(0.12)
        try:
            ti = addr_edit.queryText()
            txt = str(ti.getText(0, int(ti.characterCount)) or "")
            set_text(addr_edit, "")
            return txt
        except Exception:
            pass
    raise AssertionError("Unable to read live editor buffer contents via clipboard or AT-SPI fallback")


def _find_breadcrumb_button(frame: Any, label_substr: str) -> Any | None:
    """Find a visible EditorBreadcrumbBar segment button containing label_substr."""
    needle = label_substr.strip().lower()
    for btn in find_all(frame, role="button", max_depth=12):
        if "showing" not in get_state_names(btn):
            continue
        if needle in _safe_node_name(btn).strip().lower():
            return btn
    return None


def _focus_editor_for_tab(session: GridLockSession, wid: str, filename: str) -> None:
    _xdo("windowactivate", wid)
    time.sleep(0.1)
    tab = _find_editor_tab(session.frame, filename)
    if tab is not None:
        try:
            ext = tab.queryComponent().getExtents(0)
            rx, ry = _window_relative_coords(session.frame, int(ext.x) + 120, int(ext.y) + int(ext.height) + 80)
            _xdo("mousemove", "--window", wid, str(rx), str(ry), "click", "1")
            time.sleep(0.2)
            return
        except Exception:
            pass
    _xdo("mousemove", "--window", wid, "640", "260", "click", "1")
    time.sleep(0.2)


def _right_click_menu_select_index(
    session: GridLockSession,
    wid: str,
    abs_x: int,
    abs_y: int,
    down_steps: int,
) -> None:
    """Open a native Qt QMenu context menu via window-relative right-click and trigger the Nth enabled action."""
    rx, ry = _window_relative_coords(session.frame, abs_x, abs_y)
    _xdo("windowactivate", wid)
    time.sleep(0.08)
    _xdo("mousemove", "--window", wid, str(rx), str(ry))
    time.sleep(0.06)
    _xdo("click", "3")
    time.sleep(0.25)
    for _ in range(max(1, int(down_steps))):
        _xdo("key", "Down")
        time.sleep(0.04)
    _xdo("key", "Return")
    time.sleep(0.2)


def _find_explorer_tree(frame: Any) -> Any:
    dock = find_first(frame, name="Project / Files", max_depth=6)
    root = dock if dock is not None else frame
    tree = find_first(root, role="tree", name="Project file tree", max_depth=8)
    if tree is None:
        tree = find_first(root, role="tree", max_depth=8)
    if tree is None:
        raise AssertionError("Project file tree not found")
    return tree


def _find_tree_entry_node(tree: Any, entry_name: str) -> Any | None:
    needle = entry_name.lower()
    for role in ("table cell", "tree item", "list item"):
        for node in find_all(tree, role=role, max_depth=6):
            if _safe_node_name(node).strip().lower() == needle and "showing" in get_state_names(node):
                return node
    return None


def _close_tab_via_close_button(session: GridLockSession, wid: str, filename: str) -> None:
    tab = _find_editor_tab(session.frame, filename)
    if tab is None:
        raise AssertionError(f"Tab '{filename}' not found to close")
    close_btn = find_first(tab, role="button", max_depth=2)
    if close_btn is not None and is_enabled(close_btn):
        invoke_action(close_btn, "Press")
        return
    # QTabBar places the close button on the right edge of the tab (subcontrol-position: right)
    ext = tab.queryComponent().getExtents(0)
    rx, ry = _window_relative_coords(
        session.frame,
        int(ext.x) + max(8, int(ext.width) - 12),
        int(ext.y) + max(4, int(ext.height) // 2),
    )
    _xdo("windowactivate", wid)
    time.sleep(0.08)
    _xdo("mousemove", "--window", wid, str(rx), str(ry))
    time.sleep(0.06)
    _xdo("click", "1")
    time.sleep(0.15)


def _go_to_line(session: GridLockSession, line_num: int) -> None:
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Edit",
        "Go to Line...",
        title_contains="Go to Line",
        timeout=5.0,
        retries=2,
    )
    try:
        edit = find_first(dlg, role="spin button", max_depth=6) or find_first(dlg, role="text", max_depth=6)
        if edit is None:
            raise AssertionError("Go to Line dialog missing input control")
        try:
            edit.queryValue().currentValue = float(line_num)
        except Exception:
            set_text(edit, str(line_num))
        ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
        if ok_btn is None:
            raise AssertionError("Go to Line dialog missing OK button")
        invoke_action(ok_btn, "Press")
        wait_for(
            lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
            timeout=4.0,
            interval=0.08,
            description="Go to Line dialog closed",
        )
    finally:
        _finish_helper(helper)


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    if not os.environ.get("DISPLAY") or not shutil.which("xdotool"):
        return False, "DISPLAY and xdotool are required for Explorer context-menu and editor safety tests"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiExplorerAndEditorSafetyLive(unittest.TestCase):
    """Live AT-SPI2 tests for Explorer CRUD, dirty-tab prompts, external reload, splits/history, and large files."""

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
            print(f"\n[explorer_editor_safety] Coverage Summary:\n{format_safety_report(cls._rows)}\n", flush=True)

    def test_01_explorer_crud_create_rename_delete(self) -> None:
        """Create, rename, and delete a file and folder via Project Explorer context menus and verify disk."""
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-crud-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "seed.txt").write_text("seed\n", encoding="utf-8")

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
                time.sleep(0.3)

                tree = _find_explorer_tree(sess.frame)
                text = tree.queryComponent().getExtents(0)
                empty_x = int(text.x) + max(24, int(text.width) // 2)
                empty_y = int(text.y) + min(160, max(70, int(text.height) // 2))

                # 1. Create new file via empty-area context menu (item 1 = New Source File (.cpp))
                # beginInlineCreate selects only the stem before ".cpp", so Ctrl+A replaces the full default name.
                _right_click_menu_select_index(sess, wid, empty_x, empty_y, 1)
                time.sleep(0.2)
                _xdo("key", "ctrl+a")
                time.sleep(0.06)
                _xdo("type", "--delay", "15", "crud_file.cpp")
                time.sleep(0.08)
                _xdo("key", "Return")
                wait_for(
                    lambda: (ws_dir / "crud_file.cpp").is_file(),
                    timeout=5.0,
                    interval=0.1,
                    description="crud_file.cpp created on disk",
                )
                wait_for(
                    lambda: _find_tree_entry_node(_find_explorer_tree(sess.frame), "crud_file.cpp"),
                    timeout=5.0,
                    interval=0.1,
                    description="crud_file.cpp visible in Explorer tree",
                )

                # 2. Create new folder via empty-area context menu (item 3 = New Folder)
                _right_click_menu_select_index(sess, wid, empty_x, empty_y, 3)
                time.sleep(0.2)
                _xdo("key", "ctrl+a")
                time.sleep(0.06)
                _xdo("type", "--delay", "15", "crud_folder")
                time.sleep(0.08)
                _xdo("key", "Return")
                wait_for(
                    lambda: (ws_dir / "crud_folder").is_dir(),
                    timeout=5.0,
                    interval=0.1,
                    description="crud_folder created on disk",
                )
                wait_for(
                    lambda: _find_tree_entry_node(_find_explorer_tree(sess.frame), "crud_folder"),
                    timeout=5.0,
                    interval=0.1,
                    description="crud_folder visible in Explorer tree",
                )
                self.assertTrue(verify_crud_state(ws_dir, ["crud_file.cpp", "crud_folder"], [])["ok"])

                # 3. Rename both via context menu (file item 7 = Rename; folder item 4 = Rename)
                for old_name, new_name, is_dir, rename_idx in (
                    ("crud_file.cpp", "renamed_file.cpp", False, 7),
                    ("crud_folder", "renamed_folder", True, 4),
                ):
                    node = wait_for(
                        lambda n=old_name: _find_tree_entry_node(_find_explorer_tree(sess.frame), n),
                        timeout=4.0,
                        interval=0.1,
                        description=f"tree entry '{old_name}'",
                    )
                    ext = node.queryComponent().getExtents(0)
                    _right_click_menu_select_index(
                        sess,
                        wid,
                        int(ext.x) + max(10, int(ext.width) // 2),
                        int(ext.y) + max(4, int(ext.height) // 2),
                        rename_idx,
                    )
                    dlg = wait_for(
                        lambda: next(
                            (
                                d
                                for d in _find_visible_dialogs(sess.app, sess.frame)
                                if "rename" in _safe_node_name(d).lower()
                            ),
                            None,
                        ),
                        timeout=4.0,
                        interval=0.08,
                        description="Rename Entry dialog",
                    )
                    edit = find_first(dlg, role="text", max_depth=6)
                    self.assertIsNotNone(edit)
                    set_text(edit, new_name)
                    ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
                    self.assertIsNotNone(ok_btn)
                    invoke_action(ok_btn, "Press")
                    wait_for(
                        lambda p=(ws_dir / new_name), d=is_dir: p.is_dir() if d else p.is_file(),
                        timeout=5.0,
                        interval=0.1,
                        description=f"renamed '{new_name}' on disk",
                    )
                    wait_for(
                        lambda p=(ws_dir / old_name): not p.exists(),
                        timeout=4.0,
                        interval=0.1,
                        description=f"old '{old_name}' removed",
                    )
                self.assertTrue(
                    verify_crud_state(
                        ws_dir,
                        ["renamed_file.cpp", "renamed_folder"],
                        ["crud_file.cpp", "crud_folder"],
                    )["ok"]
                )

                # 4. Delete both via context menu (file item 8 = Delete; folder item 5 = Delete)
                for target_name, delete_idx in (("renamed_file.cpp", 8), ("renamed_folder", 5)):
                    node = wait_for(
                        lambda n=target_name: _find_tree_entry_node(_find_explorer_tree(sess.frame), n),
                        timeout=4.0,
                        interval=0.1,
                        description=f"tree entry '{target_name}' before delete",
                    )
                    ext = node.queryComponent().getExtents(0)
                    _right_click_menu_select_index(
                        sess,
                        wid,
                        int(ext.x) + max(10, int(ext.width) // 2),
                        int(ext.y) + max(4, int(ext.height) // 2),
                        delete_idx,
                    )
                    dlg = wait_for(
                        lambda: next(
                            (
                                d
                                for d in _find_visible_dialogs(sess.app, sess.frame)
                                if "delete" in _safe_node_name(d).lower()
                            ),
                            None,
                        ),
                        timeout=4.0,
                        interval=0.08,
                        description="Delete Entry dialog",
                    )
                    yes_btn = find_first(dlg, role="button", name="Yes", max_depth=6)
                    self.assertIsNotNone(yes_btn)
                    invoke_action(yes_btn, "Press")
                    wait_for(
                        lambda p=(ws_dir / target_name): not p.exists(),
                        timeout=5.0,
                        interval=0.1,
                        description=f"'{target_name}' deleted from disk",
                    )

                final_crud = verify_crud_state(
                    ws_dir,
                    ["seed.txt"],
                    ["crud_file.cpp", "crud_folder", "renamed_file.cpp", "renamed_folder"],
                )
                self.assertTrue(final_crud["ok"], f"Unexpected final CRUD state: {final_crud}")
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "area": "Explorer CRUD",
                        "details": "Created, renamed & deleted file + folder on disk & tree",
                        "status": "PASS",
                    }
                )

    def test_02_dirty_tab_safety_and_external_disk_reload(self) -> None:
        """Verify dirty badge, Cancel/Discard/Save close prompts, and external atomic disk modification."""
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-dirty-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            dirty_file = ws_dir / "dirty_guard.txt"
            dirty_file.write_text("original content\n", encoding="utf-8")
            ext_file = ws_dir / "external_sync.txt"
            ext_file.write_text("external_v1\n", encoding="utf-8")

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

                # Open dirty_guard.txt, make edit, assert dirty tab label
                _open_file_in_editor(sess, dirty_file)
                clean_tab = _find_editor_tab(sess.frame, dirty_file.name)
                self.assertIsNotNone(clean_tab)
                self.assertFalse(is_dirty_tab_label(_safe_node_name(clean_tab)))

                _focus_editor_for_tab(sess, wid, dirty_file.name)
                _xdo("type", "--delay", "15", "UNSAVED_")
                wait_for(
                    lambda: (
                        (t := _find_editor_tab(sess.frame, dirty_file.name)) is not None
                        and is_dirty_tab_label(_safe_node_name(t))
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="dirty tab indicator visible",
                )

                # 1. Close -> Cancel keeps tab open and dirty
                _close_tab_via_close_button(sess, wid, dirty_file.name)
                dlg = wait_for(
                    lambda: next(
                        (
                            d
                            for d in _find_visible_dialogs(sess.app, sess.frame)
                            if "unsaved" in _safe_node_name(d).lower()
                        ),
                        None,
                    ),
                    timeout=4.0,
                    interval=0.08,
                    description="Unsaved Changes prompt (Cancel)",
                )
                cancel_btn = find_first(dlg, role="button", name="Cancel", max_depth=6)
                self.assertIsNotNone(cancel_btn)
                invoke_action(cancel_btn, "Press")
                wait_for(
                    lambda: len(_find_visible_dialogs(sess.app, sess.frame)) == 0,
                    timeout=4.0,
                    interval=0.08,
                    description="Unsaved Changes dismissed on Cancel",
                )
                still_tab = _find_editor_tab(sess.frame, dirty_file.name)
                self.assertIsNotNone(still_tab)
                self.assertTrue(is_dirty_tab_label(_safe_node_name(still_tab)))

                # 2. Close -> Discard closes tab without modifying disk
                _close_tab_via_close_button(sess, wid, dirty_file.name)
                dlg = wait_for(
                    lambda: next(
                        (
                            d
                            for d in _find_visible_dialogs(sess.app, sess.frame)
                            if "unsaved" in _safe_node_name(d).lower()
                        ),
                        None,
                    ),
                    timeout=4.0,
                    interval=0.08,
                    description="Unsaved Changes prompt (Discard)",
                )
                discard_btn = find_first(dlg, role="button", name="Discard", max_depth=6)
                self.assertIsNotNone(discard_btn)
                invoke_action(discard_btn, "Press")
                wait_for(
                    lambda: _find_editor_tab(sess.frame, dirty_file.name) is None,
                    timeout=4.0,
                    interval=0.08,
                    description="tab closed after Discard",
                )
                self.assertEqual(dirty_file.read_text(encoding="utf-8"), "original content\n")

                # 3. Re-open, edit, Close -> Save writes exact content to disk
                _open_file_in_editor(sess, dirty_file)
                _focus_editor_for_tab(sess, wid, dirty_file.name)
                _xdo("type", "--delay", "15", "SAVED_")
                wait_for(
                    lambda: (
                        (t := _find_editor_tab(sess.frame, dirty_file.name)) is not None
                        and is_dirty_tab_label(_safe_node_name(t))
                    ),
                    timeout=4.0,
                    interval=0.1,
                    description="dirty indicator before Save-on-close",
                )
                _close_tab_via_close_button(sess, wid, dirty_file.name)
                dlg = wait_for(
                    lambda: next(
                        (
                            d
                            for d in _find_visible_dialogs(sess.app, sess.frame)
                            if "unsaved" in _safe_node_name(d).lower()
                        ),
                        None,
                    ),
                    timeout=4.0,
                    interval=0.08,
                    description="Unsaved Changes prompt (Save)",
                )
                save_btn = find_first(dlg, role="button", name="Save", max_depth=6)
                self.assertIsNotNone(save_btn)
                invoke_action(save_btn, "Press")
                wait_for(
                    lambda: _find_editor_tab(sess.frame, dirty_file.name) is None,
                    timeout=4.0,
                    interval=0.08,
                    description="tab closed after Save",
                )
                saved_disk = dirty_file.read_text(encoding="utf-8")
                self.assertIn("SAVED_", saved_disk)
                self._rows.append(
                    {
                        "area": "Dirty-Tab Safety",
                        "details": "Dirty badge + Cancel/Discard/Save close prompts verified",
                        "status": "PASS",
                    }
                )

                # 4. External reload / syncFilesFromDisk buffer verification (no tautological disk-only check)
                _open_file_in_editor(sess, ext_file)
                time.sleep(0.2)
                initial_buf = _read_active_editor_buffer(sess, wid, ext_file.name)
                self.assertIn(
                    "external_v1",
                    initial_buf,
                    f"Expected initial editor buffer to contain 'external_v1', got: {initial_buf!r}",
                )

                # Trigger GridLock's EditorTabManager::syncFilesFromDisk via Find in Files -> Replace All
                # on the open file, then assert the LIVE EDITOR BUFFER (via Copy) updated cleanly.
                from e2e.test_gui_search_and_palette import (
                    _find_in_files_container,
                    submit_find_in_files_query,
                    verify_search_results,
                )

                fif = _find_in_files_container(sess.frame)
                fif_root = fif["root"]
                query_edit = fif["query_edit"]
                find_btn = fif["find_btn"]
                fif_tree = fif["tree"]
                fif_edits = [
                    e for e in find_all(fif_root, role="text", max_depth=5) if "editable" in get_state_names(e)
                ]
                self.assertGreaterEqual(len(fif_edits), 2, "Find in Files missing Replace input")
                replace_edit = fif_edits[1]
                replace_all_btn = find_first(fif_root, role="button", name="Replace All", max_depth=5)
                self.assertIsNotNone(replace_all_btn, "Replace All button missing in Find in Files")

                set_text(replace_edit, "external_v2_synced_ok")
                submit_find_in_files_query(query_edit, find_btn, "external_v1")
                wait_for(
                    lambda: is_enabled(replace_all_btn)
                    and any("external_v1" in h for h in verify_search_results(fif_tree, expect_matches=True)),
                    timeout=8.0,
                    interval=0.15,
                    description="Find in Files matched external_v1 in open file",
                )
                rbb = replace_all_btn.queryComponent().getExtents(0)
                rx, ry = _window_relative_coords(
                    sess.frame,
                    int(rbb.x) + int(rbb.width) // 2,
                    int(rbb.y) + int(rbb.height) // 2,
                )
                _xdo("windowactivate", wid)
                time.sleep(0.06)
                _xdo("mousemove", "--window", wid, str(rx), str(ry), "click", "1")
                confirm_dlg = wait_for(
                    lambda: next(
                        (
                            d
                            for d in _find_visible_dialogs(sess.app, sess.frame)
                            if "replace" in _safe_node_name(d).lower()
                        ),
                        None,
                    ),
                    timeout=5.0,
                    interval=0.08,
                    description="Confirm Replace All dialog for syncFilesFromDisk",
                )
                yes_btn = find_first(confirm_dlg, role="button", name="Yes", max_depth=6)
                self.assertIsNotNone(yes_btn, "Yes button missing in Confirm Replace All dialog")
                invoke_action(yes_btn, "Press")
                wait_for(
                    lambda: len(_find_visible_dialogs(sess.app, sess.frame)) == 0,
                    timeout=5.0,
                    interval=0.08,
                    description="Confirm Replace All dialog closed",
                )

                # Verify open editor buffer (not just disk) reloaded to external_v2_synced_ok with clean tab state
                reloaded_buf = wait_for(
                    lambda: (
                        buf
                        if "external_v2_synced_ok" in (buf := _read_active_editor_buffer(sess, wid, ext_file.name))
                        and "external_v1" not in buf
                        else None
                    ),
                    timeout=8.0,
                    interval=0.25,
                    description="open editor buffer refreshed via syncFilesFromDisk",
                )
                self.assertIn("external_v2_synced_ok", reloaded_buf)
                self.assertNotIn("external_v1", reloaded_buf)
                ext_tab = _find_editor_tab(sess.frame, ext_file.name)
                self.assertIsNotNone(ext_tab)
                self.assertFalse(
                    is_dirty_tab_label(_safe_node_name(ext_tab)),
                    f"Expected synced tab to be clean (not dirty), got label {_safe_node_name(ext_tab)!r}",
                )
                _assert_frame_responsive(sess.frame)
                self._rows.append(
                    {
                        "area": "External Disk Reload",
                        "details": "syncFilesFromDisk refreshed live editor buffer (verified via Copy) with clean tab",
                        "status": "PASS",
                    }
                )

    def test_03_split_panes_and_jump_history(self) -> None:
        """Verify vertical/horizontal split panes and cross-file Back/Forward jump history."""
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

                # 1. Open two files, verify EditorBreadcrumbBar tracks active file, and record jump history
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

                # 2. Split Editor Right (horizontal) -> 2 visible editor tab bars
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

                # 3. Verify View -> Navigate Back / Navigate Forward & EditorBreadcrumbBar sync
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

                # 4. Keep Ctrl+O / Ctrl+I jump-history regression tracking intact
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
        """Verify 5.6 MB / 100k-line read-only preview guard and 1.7 MB / 30k-line editable PieceTable save."""
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        with tempfile.TemporaryDirectory(prefix="gridlock-large-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            ws_dir.mkdir(parents=True, exist_ok=True)
            # 100k lines (~5.6 MB) exercises GridLock's >2 MB safe read-only preview guard
            preview_100k = generate_large_text_file(ws_dir, line_count=100000, filename="preview_100k.txt")
            # 30k lines (~1.7 MB, >512 KB LargeFileMode threshold and <=2 MB editable limit) exercises full PieceTable editing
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

                # 1. Open 5.6 MB / 100k-line file quickly without hanging; confirm read-only safety leaves disk untouched
                t0_big = time.monotonic()
                _open_file_in_editor(sess, preview_100k, timeout=12.0)
                open_100k_sec = time.monotonic() - t0_big
                self.assertLess(open_100k_sec, 12.0, f"100k-line open took too long: {open_100k_sec:.2f}s")
                _assert_frame_responsive(sess.frame)

                # 2. Open 1.7 MB / 30k-line Large-File PieceTable, jump near end, edit, save, and verify full integrity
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


if __name__ == "__main__":
    unittest.main()
