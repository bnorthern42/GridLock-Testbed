"""Additional helper utilities for e2e/debugger/test_gui_debugger_edge_cases.py."""

from __future__ import annotations

import ctypes
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.debugger.debugger_edge_helpers import (  # noqa: E402
    _editor_gutter_node_bounds,
    _find_line_bp_dialog_atspi,
    _find_line_bp_x11_windows,
    _has_line_bp_in_dock,
    _is_logpoint_in_dock,
    _is_showing,
    _read_breakpoints_dock_cells,
    _read_text_tail,
    _x11_windows_for_pid,
    count_breakpoints_dock_rows_for_location,
    gutter_remove_menu_step,
)
from e2e.editor.test_gui_explorer_and_editor_safety import (  # noqa: E402
    _find_x11_window_id,
    _go_to_line,
    _window_relative_coords,
)
from e2e.pyatspi_smoke import _safe_node_name  # noqa: E402


def _remove_line_bp_via_gutter(
    session: GridLockSession,
    filename: str,
    target_line: int,
) -> None:
    """Remove a regular line BP or logpoint via the gutter context menu and verify
    removal in Breakpoints dock.
    """
    is_log = _is_logpoint_in_dock(session.frame, filename, target_line)
    steps = gutter_remove_menu_step(is_log)
    _right_click_editor_gutter_at_line(session, filename, target_line, menu_down_steps=steps)
    wait_for(
        lambda: count_breakpoints_dock_rows_for_location(
            _read_breakpoints_dock_cells(session.frame), filename, target_line
        )
        == 0,
        timeout=5.0,
        interval=0.1,
        description=f"{filename}:{target_line} removed from Breakpoints dock via gutter menu",
    )
    wait_for(
        lambda: _find_line_bp_dialog_atspi(session.app, session.frame) is None
        and len(_find_line_bp_x11_windows(session.pid)) == 0,
        timeout=3.0,
        interval=0.08,
        description="no lingering Line Breakpoint dialog after gutter removal",
    )
    time.sleep(0.3)


def open_x11_popup_menu_with_retry(
    list_windows: Any,
    trigger_right_click: Any,
    *,
    description: str = "context menu",
    max_attempts: int = 3,
    poll_timeout: float = 1.2,
    poll_interval: float = 0.06,
    retry_delay: float = 0.15,
    sleep_fn: Any = time.sleep,
    monotonic_fn: Any = time.monotonic,
) -> set[str]:
    """Retry right-click until a new X11 popup window appears, or raise
    AssertionError on exhaustion.
    """
    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        wins_before = set(list_windows())
        trigger_right_click()
        deadline = float(monotonic_fn()) + float(poll_timeout)
        while True:
            new_wins = set(list_windows()) - wins_before
            if new_wins:
                return new_wins
            if float(monotonic_fn()) >= deadline:
                break
            sleep_fn(poll_interval)
        if attempt + 1 < attempts:
            sleep_fn(retry_delay)
    raise AssertionError(
        f"Timed out waiting for X11 popup {description} to open after {attempts} attempt(s)"
    )


def _right_click_editor_gutter_at_line(
    session: GridLockSession,
    filename: str,
    target_line: int,
    *,
    menu_down_steps: int,
) -> str:
    """Scroll target_line to center, right-click LineNumberArea via XTEST until
    popup menu opens, choose Nth item.
    """
    _go_to_line(session, target_line)
    time.sleep(0.25)
    wid = _find_x11_window_id(session.pid)
    gx, gy = _editor_gutter_node_bounds(session.frame, filename)
    rx, ry = _window_relative_coords(session.frame, gx, gy)

    def _trigger() -> None:
        subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
        time.sleep(0.12)
        subprocess.run(["xdotool", "mousemove", "--window", wid, "--sync", str(rx), str(ry)], check=False)
        time.sleep(0.1)
        subprocess.run(["xdotool", "click", "3"], check=False)

    popup_wins = open_x11_popup_menu_with_retry(
        lambda: _x11_windows_for_pid(session.pid),
        _trigger,
        description=f"gutter context menu for {filename}:{target_line} at rel=({rx},{ry})",
        max_attempts=3,
        poll_timeout=1.2,
    )

    time.sleep(0.12)
    for _ in range(max(1, int(menu_down_steps))):
        subprocess.run(["xdotool", "key", "Down"], check=False)
        time.sleep(0.06)
    subprocess.run(["xdotool", "key", "Return"], check=False)
    wait_for(
        lambda: not (popup_wins & set(_x11_windows_for_pid(session.pid))),
        timeout=3.0,
        interval=0.06,
        description="gutter popup context menu closed after selection",
    )
    time.sleep(0.25)
    return wid


def _insert_temporary_bp_via_gutter_menu(
    session: GridLockSession,
    filename: str,
    target_line: int,
) -> None:
    """Insert a one-shot temporary breakpoint (tbreak) via gutter context menu
    item 'Insert Temporary Breakpoint (tbreak)'.
    """
    has_bp = _has_line_bp_in_dock(session.frame, filename, target_line)
    # Menu order in createBreakpointContextMenuAtLine:
    # No existing BP: 1=Add Conditional Breakpoint..., 2=Insert Temporary
    # Breakpoint (tbreak)
    # Existing BP:    1=Disable/Enable Breakpoint, 2=Edit Breakpoint /
    # Condition..., 3=Insert Temporary Breakpoint (tbreak)
    steps = 3 if has_bp else 2
    _right_click_editor_gutter_at_line(session, filename, target_line, menu_down_steps=steps)
    time.sleep(0.35)


def _configure_line_bp_via_dialog(
    session: GridLockSession,
    filename: str,
    target_line: int,
    *,
    condition: str | None = None,
    ignore_count: int | None = None,
    temporary: bool | None = None,
    logpoint_msg: str | None = None,
    remove: bool = False,
) -> None:
    """Open ConditionalBreakpointDialog ('Line Breakpoint') on
    filename:target_line and apply or remove it.
    """
    if remove:
        _remove_line_bp_via_gutter(session, filename, target_line)
        return

    if temporary and not condition and ignore_count is None and logpoint_msg is None:
        _insert_temporary_bp_via_gutter_menu(session, filename, target_line)
        return

    has_bp = _has_line_bp_in_dock(session.frame, filename, target_line)
    # No existing BP: 1=Add Conditional Breakpoint...; Existing BP: 1=Disable,
    # 2=Edit Breakpoint / Condition...
    steps = 2 if has_bp else 1
    _right_click_editor_gutter_at_line(session, filename, target_line, menu_down_steps=steps)

    # Prefer direct AT-SPI2 interaction (Prompt 645 drops Qt::Popup so child
    # controls are accessible directly)
    dlg = wait_for(
        lambda: _find_line_bp_dialog_atspi(session.app, session.frame),
        timeout=5.0,
        interval=0.08,
        description=f"AT-SPI2 ConditionalBreakpointDialog ('Line Breakpoint') for {filename}:{target_line}",
    )

    if temporary is not None:
        tmp_chk = find_first(dlg, role="check box", name="Temporary (one-shot tbreak)", max_depth=8)
        if tmp_chk is None:
            raise AssertionError("ConditionalBreakpointDialog missing Temporary (one-shot tbreak) checkbox")
        if is_checked(tmp_chk) != temporary:
            invoke_action(tmp_chk, "Press")
            wait_for(
                lambda: is_checked(tmp_chk) == temporary,
                timeout=2.0,
                interval=0.05,
                description=f"Temporary checkbox set to {temporary}",
            )

    if condition is not None:
        cond_edit = find_first(dlg, role="text", name="Breakpoint Condition", max_depth=8)
        if cond_edit is None:
            raise AssertionError("ConditionalBreakpointDialog missing 'Breakpoint Condition' text input")
        set_text(cond_edit, condition)

    if ignore_count is not None:
        ign_spin = find_first(dlg, role="spin button", name="Ignore Hit Count", max_depth=8)
        if ign_spin is None:
            raise AssertionError("ConditionalBreakpointDialog missing 'Ignore Hit Count' spin button")
        set_spin_value(ign_spin, float(ignore_count))

    if logpoint_msg is not None:
        lp_chk = find_first(dlg, role="check box", name="Logpoint", max_depth=8) or find_first(
            dlg, role="check box", name="Logpoint:", max_depth=8
        )
        if lp_chk is None:
            raise AssertionError("ConditionalBreakpointDialog missing 'Logpoint' checkbox")
        if not is_checked(lp_chk):
            invoke_action(lp_chk, "Press")
            wait_for(lambda: is_checked(lp_chk), timeout=2.0, interval=0.05, description="Logpoint checked")
        lp_edit = wait_for(
            lambda: (
                e
                if (e := find_first(dlg, role="text", name="Logpoint Message", max_depth=8)) is not None
                and is_enabled(e)
                else None
            ),
            timeout=2.5,
            interval=0.05,
            description="'Logpoint Message' text input enabled",
        )
        set_text(lp_edit, logpoint_msg)

    done_btn = find_first(dlg, role="button", name="Done", max_depth=8)
    if done_btn is None:
        raise AssertionError("ConditionalBreakpointDialog missing 'Done' button")
    invoke_action(done_btn, "Press")
    wait_for(
        lambda: _find_line_bp_dialog_atspi(session.app, session.frame) is None
        and len(_find_line_bp_x11_windows(session.pid)) == 0,
        timeout=4.0,
        interval=0.08,
        description="ConditionalBreakpointDialog closed after Done",
    )
    time.sleep(0.35)


def _add_rbreak_via_dialog(session: GridLockSession, pattern: str) -> None:
    """Install a function-regex breakpoint via Debug -> Break on Function Regex
    (rbreak)...
    """
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Debug",
        "Break on Function Regex (rbreak)...",
        title_contains="rbreak",
        timeout=6.0,
        retries=2,
    )
    try:
        edit = find_first(dlg, role="text", max_depth=6)
        ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
        if edit is None or ok_btn is None:
            raise AssertionError("rbreak dialog missing text input or OK button")
        set_text(edit, pattern)
        invoke_action(ok_btn, "Press")
        wait_for(
            lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
            timeout=4.0,
            interval=0.08,
            description="rbreak dialog closed",
        )
    finally:
        _finish_helper(helper)
    time.sleep(0.35)


def _create_watchpoint_via_ecc_dialog(
    session: GridLockSession,
    expr: str,
) -> None:
    """Open Execution Control Center -> + New Event Point -> Data watchpoint for
    expr.
    """
    import pyatspi  # type: ignore[import-not-found]

    ecc_dlg, ecc_h = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Debug",
        "Execution Control Center...",
        title_contains="Execution Control Center",
        timeout=6.0,
        retries=2,
    )
    try:
        wp_nav = find_first(ecc_dlg, role="button", name_regex=r"Watchpoints", max_depth=10)
        if wp_nav is not None:
            invoke_action(wp_nav, "Press")
            time.sleep(0.15)
        new_btn = wait_for(
            lambda: find_first(ecc_dlg, role="button", name="+ New Event Point", max_depth=10),
            timeout=4.0,
            interval=0.08,
            description="+ New Event Point button in Execution Control Center",
        )
        # Click via XTEST on button extents so modal
        # EventPointEditorDialog::exec() never blocks pyatspi
        nbb = new_btn.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        subprocess.run(
            ["xdotool", "mousemove", "--sync", str(int(nbb.x + nbb.width // 2)), str(int(nbb.y + nbb.height // 2)), "click", "1"],
            check=False,
        )
        ep_dlg = wait_for(
            lambda: next(
                (
                    d
                    for d in _find_visible_dialogs(session.app, session.frame)
                    if "create event point" in _safe_node_name(d).lower()
                ),
                None,
            ),
            timeout=5.0,
            interval=0.08,
            description="Create Event Point dialog",
        )
        # Ensure Data watchpoint page is active (Watchpoints nav already
        # selects it, verify combo)
        type_combo = find_first(ep_dlg, role="combo box", max_depth=10)
        if type_combo is not None and "watchpoint" not in _safe_node_name(type_combo).lower():
            wp_item = find_first(type_combo, role="list item", name="Data watchpoint", max_depth=4)
            if wp_item is not None:
                invoke_action(wp_item)
                time.sleep(0.15)
        edits = [e for e in find_all(ep_dlg, role="text", max_depth=12) if _is_showing(e) and is_enabled(e)]
        if not edits:
            raise AssertionError("Create Event Point (Data watchpoint) missing expression text input")
        set_text(edits[0], expr)
        create_btn = find_first(ep_dlg, role="button", name="Create Event Point", max_depth=10)
        if create_btn is None:
            raise AssertionError("Create Event Point dialog missing 'Create Event Point' button")
        invoke_action(create_btn, "Press")
        wait_for(
            lambda: all(
                "create event point" not in _safe_node_name(d).lower()
                for d in _find_visible_dialogs(session.app, session.frame)
            ),
            timeout=4.0,
            interval=0.08,
            description="Create Event Point dialog closed",
        )
        _dismiss_dialogs(session.app, session.frame)
    finally:
        _finish_helper(ecc_h)
    time.sleep(0.35)


def _trigger_jump_via_dialog(
    session: GridLockSession,
    target_line: int,
) -> None:
    """Invoke Debug -> Set Next Statement / Jump... via subprocess helper, enter
    target_line, confirm hazard if shown.
    """
    dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Debug",
        "Set Next Statement / Jump...",
        title_contains="Jump",
        timeout=6.0,
        retries=2,
    )
    try:
        title = _safe_node_name(dlg).lower()
        if "hazard" in title:
            yb = find_first(dlg, role="button", name="Yes", max_depth=6)
            if yb is None:
                raise AssertionError("Jump Hazard dialog missing Yes button")
            invoke_action(yb, "Press")
        else:
            spin = find_first(dlg, role="spin button", max_depth=6)
            edit = find_first(dlg, role="text", max_depth=6)
            if spin is not None:
                set_spin_value(spin, float(target_line))
            elif edit is not None:
                set_text(edit, str(target_line))
            else:
                raise AssertionError("Set Next Statement / Jump dialog missing line input")
            ok_btn = find_first(dlg, role="button", name="OK", max_depth=6)
            if ok_btn is None:
                raise AssertionError("Set Next Statement / Jump dialog missing OK button")
            invoke_action(ok_btn, "Press")

            # Handle optional follow-up lexical-scope Hazard confirmation if
            # shown
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                dlgs = _find_visible_dialogs(session.app, session.frame)
                if not dlgs:
                    break
                for d in dlgs:
                    if "hazard" in _safe_node_name(d).lower():
                        yb = find_first(d, role="button", name="Yes", max_depth=6)
                        if yb is not None:
                            invoke_action(yb, "Press")
                            time.sleep(0.15)
                time.sleep(0.08)
        wait_for(
            lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
            timeout=4.0,
            interval=0.08,
            description="Set Next Statement / Jump dialogs closed",
        )
    finally:
        _finish_helper(helper)
    time.sleep(0.4)


def _trigger_force_early_return_via_dialog(
    session: GridLockSession,
    return_expr: str = "42",
) -> None:
    """Invoke Debug -> Force Early Return... via subprocess helper, enter
    return_expr, and confirm warning modal.
    """
    in_dlg, helper = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Debug",
        "Force Early Return...",
        title_contains="Force Early Return",
        timeout=6.0,
        retries=2,
    )
    try:
        edit = find_first(in_dlg, role="text", max_depth=6)
        ok_btn = find_first(in_dlg, role="button", name="OK", max_depth=6)
        if edit is None or ok_btn is None:
            raise AssertionError("Force Early Return dialog missing text input or OK button")
        set_text(edit, return_expr)
        invoke_action(ok_btn, "Press")

        conf_dlg = wait_for(
            lambda: next(
                (
                    d
                    for d in _find_visible_dialogs(session.app, session.frame)
                    if "confirm force early return" in _safe_node_name(d).lower()
                ),
                None,
            ),
            timeout=4.0,
            interval=0.08,
            description="Confirm Force Early Return dialog",
        )
        yes_btn = find_first(conf_dlg, role="button", name="Yes", max_depth=6)
        if yes_btn is None:
            raise AssertionError("Confirm Force Early Return dialog missing Yes button")
        invoke_action(yes_btn, "Press")
        wait_for(
            lambda: len(_find_visible_dialogs(session.app, session.frame)) == 0,
            timeout=4.0,
            interval=0.08,
            description="Force Early Return dialogs closed",
        )
    finally:
        _finish_helper(helper)
    time.sleep(0.4)


def compute_disasm_row_click_y(
    node_y: int,
    node_height: int,
    target_line_idx: int,
    scroll_value: int,
    line_height: int,
) -> int:
    """Compute an in-bounds screen Y coordinate for target_line_idx using
    QPlainTextEdit vertical scroll offset.
    """
    if line_height <= 0 or node_height <= 8:
        raise AssertionError(
            f"Invalid DisassemblyTextEdit metrics: node_y={node_y}, node_height={node_height}, line_height={line_height}"
        )
    rel_row = int(target_line_idx) - int(scroll_value)
    if rel_row < 0:
        raise AssertionError(
            f"Disassembly target line {target_line_idx} is scrolled above viewport (scroll_value={scroll_value})"
        )
    click_y = int(node_y) + rel_row * int(line_height) + int(line_height) // 2
    min_y = int(node_y) + 2
    max_y = int(node_y) + int(node_height) - 2
    if not (min_y <= click_y <= max_y):
        raise AssertionError(
            f"Disassembly target line {target_line_idx} click_y={click_y} outside viewport [{min_y}, {max_y}]"
        )
    return click_y


def _x11_send_keysym(win_id: int, keysym: int, *, state: int = 0) -> None:
    """Send an unmodified X11 KeyPress+KeyRelease directly to win_id via libX11
    XSendEvent (avoids xdotool Ctrl+F9).
    """
    lib_x11 = ctypes.CDLL("libX11.so.6")
    err_cb_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    noop_cb = err_cb_type(lambda _dpy, _ev: 0)
    lib_x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    lib_x11.XSetErrorHandler.restype = ctypes.c_void_p
    lib_x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib_x11.XOpenDisplay.restype = ctypes.c_void_p
    lib_x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    lib_x11.XDefaultRootWindow.restype = ctypes.c_ulong
    lib_x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib_x11.XKeysymToKeycode.restype = ctypes.c_uint
    lib_x11.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
    lib_x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib_x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

    class _XKeyEvent(ctypes.Structure):
        _fields_ = [
            ("type", ctypes.c_int),
            ("serial", ctypes.c_ulong),
            ("send_event", ctypes.c_int),
            ("display", ctypes.c_void_p),
            ("window", ctypes.c_ulong),
            ("root", ctypes.c_ulong),
            ("subwindow", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("x", ctypes.c_int),
            ("y", ctypes.c_int),
            ("x_root", ctypes.c_int),
            ("y_root", ctypes.c_int),
            ("state", ctypes.c_uint),
            ("keycode", ctypes.c_uint),
            ("same_screen", ctypes.c_int),
        ]

    class _XEvent(ctypes.Union):
        _fields_ = [("xkey", _XKeyEvent), ("pad", ctypes.c_long * 24)]

    prev_handler = lib_x11.XSetErrorHandler(ctypes.cast(noop_cb, ctypes.c_void_p))
    dpy = lib_x11.XOpenDisplay(None)
    if not dpy:
        lib_x11.XSetErrorHandler(prev_handler)
        raise AssertionError("XOpenDisplay(None) failed while sending X11 keysym")
    try:
        root = lib_x11.XDefaultRootWindow(dpy)
        kc = int(lib_x11.XKeysymToKeycode(dpy, int(keysym)))
        if kc <= 0:
            raise AssertionError(f"XKeysymToKeycode returned {kc} for keysym 0x{keysym:x}")
        for etype, mask in ((2, 1), (3, 2)):  # KeyPress / KeyRelease
            ev = _XEvent()
            ev.xkey.type = etype
            ev.xkey.display = dpy
            ev.xkey.window = int(win_id)
            ev.xkey.root = root
            ev.xkey.state = int(state)
            ev.xkey.keycode = kc
            ev.xkey.same_screen = 1
            lib_x11.XSendEvent(dpy, int(win_id), 1, mask, ctypes.byref(ev))
            lib_x11.XSync(dpy, 0)
            time.sleep(0.03)
    finally:
        lib_x11.XCloseDisplay(dpy)
        lib_x11.XSetErrorHandler(prev_handler)


def _toggle_next_address_bp_via_disasm_ui(
    session: GridLockSession,
    current_pc_hex: str,
) -> str:
    """Right-click the next instruction after current_pc_hex in DisassemblyView
    and click Toggle Breakpoint (0x...).
    """
    import pyatspi  # type: ignore[import-not-found]

    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
    dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2) if tb else None
    if dbg_btn is not None and not is_checked(dbg_btn):
        invoke_action(dbg_btn, "Press")
        wait_for(lambda: is_checked(dbg_btn), timeout=3.0, interval=0.05, description="DEBUG perspective active")
        time.sleep(0.2)

    disasm_line_re = re.compile(
        r"(?m)^\s*(?:=>\s*)?0x[0-9a-fA-F]{4,}\s*(?:<[^>\n]+>)?:\s*[a-zA-Z]"
    )

    def _find_visible_disasm_node() -> Any | None:
        for n in find_all(session.frame, role="text", max_depth=14):
            if not _is_showing(n):
                continue
            txt = _read_text_tail(n, max_chars=24000)
            if disasm_line_re.search(txt):
                return n
        return None

    def _ensure_linear_disasm_mode() -> None:
        lin_btn = find_first(session.frame, role="button", name="Linear (Space)", max_depth=14)
        if lin_btn is not None and _is_showing(lin_btn):
            invoke_action(lin_btn, "Press")
            time.sleep(0.25)

    _ensure_linear_disasm_mode()
    disasm_node = _find_visible_disasm_node()
    if disasm_node is None:
        cfg_btn = find_first(session.frame, role="button", name="CFG (Space)", max_depth=14)
        disasm_already_open = cfg_btn is not None and _is_showing(cfg_btn)
        if not disasm_already_open:
            mb = find_first(session.frame, role="menu bar", max_depth=3)
            vm = find_first(mb, role="menu item", name="View", max_depth=2) if mb else None
            dis_act = find_first(vm, role="menu item", name="Toggle Disassembly Split", max_depth=4) if vm else None
            if dis_act is not None:
                invoke_action(dis_act)
                time.sleep(0.35)
        _ensure_linear_disasm_mode()
        disasm_node = wait_for(
            _find_visible_disasm_node,
            timeout=5.0,
            interval=0.1,
            description="Visible DisassemblyTextEdit node in DEBUG perspective",
        )

    cur_pc_val = int(current_pc_hex, 16)
    ti = disasm_node.queryText()
    full_len = int(getattr(ti, "characterCount", 0))
    full_txt = str(ti.getText(0, full_len) or "")
    lines = full_txt.splitlines()
    seen_cur = False
    candidates: list[tuple[str, int]] = []
    for line_idx, ln in enumerate(lines):
        m = re.search(r"(0x[0-9a-fA-F]{4,})", ln)
        if m:
            addr_str = m.group(1)
            addr_val = int(addr_str, 16)
            if addr_val == cur_pc_val:
                seen_cur = True
            elif seen_cur and addr_val > cur_pc_val:
                candidates.append((addr_str, line_idx))
                if len(candidates) >= 8:
                    break

    if not candidates:
        raise AssertionError(
            f"Could not find next instruction line after {current_pc_hex} in DisassemblyView: {full_txt[:400]!r}"
        )

    node_ext = disasm_node.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
    vscroll = None
    scroll_val = 0
    parent_node = getattr(disasm_node, "parent", None)
    if parent_node is not None:
        for sb in find_all(parent_node, role="scroll bar", max_depth=3):
            try:
                sext = sb.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                if sext.height > sext.width:
                    vscroll = sb
                    scroll_val = int(round(sb.queryValue().currentValue))
                    break
            except Exception:
                continue

    line_h = 17
    try:
        _, _, _, ch = ti.getCharacterExtents(0, pyatspi.DESKTOP_COORDS)
        if 10 <= int(ch) <= 36:
            line_h = int(ch)
    except Exception:
        # Best-effort AT-SPI2/UI probe; continue on transient error.
        pass

    # If the first candidate line is scrolled outside the visible viewport,
    # scroll the vertical bar directly via AT-SPI2.
    if vscroll is not None and candidates:
        first_line_idx = candidates[0][1]
        visible_rows = max(4, int(node_ext.height) // max(1, line_h))
        if first_line_idx < scroll_val or first_line_idx >= scroll_val + visible_rows - 1:
            try:
                v_iface = vscroll.queryValue()
                target_scroll = max(float(v_iface.minimumValue), min(float(v_iface.maximumValue), float(max(0, first_line_idx - 2))))
                v_iface.currentValue = target_scroll
                time.sleep(0.15)
                scroll_val = int(round(v_iface.currentValue))
            except Exception:
                # Best-effort AT-SPI2/UI probe; continue on transient error.
                pass
        # Guard against mismatched/stale scrollbar readings when document fits
        # cleanly from line 0.
        if scroll_val >= len(lines):
            scroll_val = 0

    chosen_addr: str | None = None
    click_y = 0
    last_err = ""
    for cand_addr, cand_line_idx in candidates:
        try:
            click_y = compute_disasm_row_click_y(
                int(node_ext.y),
                int(node_ext.height),
                cand_line_idx,
                scroll_val,
                line_h,
            )
            chosen_addr = cand_addr
            break
        except AssertionError as exc:
            last_err = str(exc)

    if chosen_addr is None:
        raise AssertionError(
            f"No candidate disassembly instruction after {current_pc_hex} visible in viewport "
            f"(scroll_val={scroll_val}, line_h={line_h}, last_err={last_err})"
        )

    wid = _find_x11_window_id(session.pid)
    # Right-click inside the instruction text column (well past the 52px
    # BranchFlowGutter) using popup retry guard
    click_x = int(node_ext.x) + min(max(80, int(node_ext.width) // 3), max(80, int(node_ext.width) - 24))
    rx, ry = _window_relative_coords(session.frame, click_x, click_y)

    def _trigger_disasm_rc() -> None:
        subprocess.run(["xdotool", "windowactivate", "--sync", wid], check=False)
        time.sleep(0.12)
        subprocess.run(["xdotool", "mousemove", "--window", wid, "--sync", str(rx), str(ry)], check=False)
        time.sleep(0.08)
        subprocess.run(["xdotool", "click", "3"], check=False)

    popup_wins = open_x11_popup_menu_with_retry(
        lambda: _x11_windows_for_pid(session.pid),
        _trigger_disasm_rc,
        description=f"DisassemblyTextEdit context menu for {chosen_addr} at rel=({rx},{ry})",
        max_attempts=3,
        poll_timeout=1.2,
    )

    # Read-only QPlainTextEdit::createStandardContextMenu(): Copy (disabled if
    # n_sel==0), Select All, sep, Toggle Breakpoint (0x...)
    n_sel = 0
    try:
        n_sel = int(ti.getNSelections())
    except Exception:
        n_sel = 0
    down_steps = 3 if n_sel > 0 else 2
    time.sleep(0.12)
    for _ in range(down_steps):
        subprocess.run(["xdotool", "key", "Down"], check=False)
        time.sleep(0.06)
    subprocess.run(["xdotool", "key", "Return"], check=False)
    wait_for(
        lambda: not (popup_wins & set(_x11_windows_for_pid(session.pid))),
        timeout=3.0,
        interval=0.06,
        description=f"DisassemblyTextEdit popup closed after Toggle Breakpoint ({chosen_addr})",
    )
    time.sleep(0.45)
    return chosen_addr
