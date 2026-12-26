"""Helper utilities for e2e/editor/test_gui_explorer_and_editor_safety.py."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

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
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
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


def _open_file_in_editor(
    session: GridLockSession,
    file_path: Path,
    *,
    timeout: float = 10.0,
) -> None:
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
    """Return showing, non-empty page tab lists belonging to editor panes
    (excluding bottom console tabs).
    """
    bars: list[Any] = []
    for tbl in find_all(frame, role="page tab list", max_depth=10):
        if "showing" not in get_state_names(tbl):
            continue
        names = [_safe_node_name(c) for c in find_all(tbl, role="page tab", max_depth=2) if _safe_node_name(c)]
        if not names:
            continue
        # Exclude bottom dock tab bar (Build, GDB Console, Memory View,
        # Terminal, Git)
        if any(n in ("GDB Console", "Memory View", "Program Output", "Reference Manual") for n in names):
            continue
        bars.append(tbl)
    return bars


def _window_relative_coords(
    frame: Any,
    abs_x: int,
    abs_y: int,
) -> tuple[int, int]:
    """Convert global AT-SPI2 screen coordinates to window-relative X11
    coordinates for xdotool --window.
    """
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
    """Clear clipboard before a copy probe so stale text can never produce a false
    positive.
    """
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


def _read_active_editor_buffer(
    session: GridLockSession,
    wid: str,
    filename: str,
) -> str:
    """Read the live open editor buffer via Select-All + Copy (never reading from
    disk).
    """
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

    # Fallback when no clipboard CLI is installed: paste into toolbar Go to
    # Address input and read AT-SPI text.
    addr_edit = find_first(session.frame, role="text", name="Go to Address or Symbol", max_depth=6)
    if addr_edit is not None:
        set_text(addr_edit, "")
        try:
            addr_edit.queryComponent().grabFocus()
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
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
            # Best-effort AT-SPI2/UI probe; continue on transient error.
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


def _focus_editor_for_tab(
    session: GridLockSession,
    wid: str,
    filename: str,
) -> None:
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
            # Best-effort AT-SPI2/UI probe; continue on transient error.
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
    """Open a native Qt QMenu context menu via window-relative right-click and
    trigger the Nth enabled action.
    """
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


def _close_tab_via_close_button(
    session: GridLockSession,
    wid: str,
    filename: str,
) -> None:
    tab = _find_editor_tab(session.frame, filename)
    if tab is None:
        raise AssertionError(f"Tab '{filename}' not found to close")
    close_btn = find_first(tab, role="button", max_depth=2)
    if close_btn is not None and is_enabled(close_btn):
        invoke_action(close_btn, "Press")
        return
    # QTabBar places the close button on the right edge of the tab
    # (subcontrol-position: right)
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
