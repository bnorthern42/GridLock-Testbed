"""Disassembly breakpoint and X11 keysym UI helpers for debugger edge cases."""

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
    wait_for,
)
from e2e.debugger.debugger_edge_helpers import (  # noqa: E402
    _is_showing,
    _read_text_tail,
    _x11_windows_for_pid,
)
from e2e.editor.test_gui_explorer_and_editor_safety import (  # noqa: E402
    _find_x11_window_id,
    _window_relative_coords,
)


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
