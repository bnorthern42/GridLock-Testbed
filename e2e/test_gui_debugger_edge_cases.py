"""Live pyatspi GUI tests for debugger edge cases: conditional/hit/log breakpoints, hardware watchpoints, DifferentialGrid, stepping depth, reverse stepping, bulk breakpoints, and GDB crash recovery."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import signal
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
    is_checked,
    is_enabled,
    set_spin_value,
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
from e2e.test_gui_explorer_and_editor_safety import (  # noqa: E402
    _find_x11_window_id,
    _go_to_line,
    _window_relative_coords,
)
from e2e.test_gui_git_vcs import _read_text_node  # noqa: E402
from e2e.test_gui_hpc_execution import (  # noqa: E402
    HEX_ADDR_RE,
    _add_function_breakpoint,
    _stop_session_if_active,
    parse_disasm_address_header,
    verify_call_stack_has_frame,
    verify_registers_populated,
)
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)

DEBUGGER_COMM_NAMES: frozenset[str] = frozenset({"gdb", "lldb-dap", "lldb"})


def generate_bulk_breakpoints_list(count: int = 250, *, prefix: str = "bp_sym_") -> list[str]:
    """Generate `count` unique breakpoint descriptors for bulk breakpoint stress testing."""
    n = max(1, int(count))
    return [f"{prefix}{i}" for i in range(1, n + 1)]


def gutter_remove_menu_step(is_logpoint: bool) -> int:
    """Return 1-based Down-arrow menu step for Remove Breakpoint / Remove Timepoint/Logpoint in gutter menu."""
    # createGutterTimepointOrLogpointMenuAtLine:
    # 1=Edit in ECC, 2=Open Timing/Hit Log, 3=Edit Logpoint Message..., 4=Toggle Enabled, 5=Remove Timepoint / Logpoint
    # createBreakpointContextMenuAtLine (existing BP):
    # 1=Disable/Enable Breakpoint, 2=Edit Breakpoint / Condition..., 3=Insert Temporary Breakpoint, 4=Remove Breakpoint
    return 5 if is_logpoint else 4


def count_breakpoints_dock_rows_for_location(
    cell_texts: Sequence[str],
    filename: str,
    line: int,
) -> int:
    """Count Breakpoints dock row cells matching filename:line (including [log] entries, excluding prefix lines)."""
    pat = re.compile(rf"(?:^|\s|\[log\]\s*){re.escape(filename)}:{int(line)}(?:\b|$)", re.IGNORECASE)
    return sum(1 for txt in cell_texts if pat.search(str(txt or "").strip()))


def count_gdb_breakpoints_for_location(info_breakpoints_text: str, filename: str, line: int) -> int:
    """Count GDB `info breakpoints` table rows matching filename:line."""
    pat = re.compile(
        rf"^\s*\d+\s+(?:hw\s+)?breakpoint\b.*{re.escape(filename)}:{int(line)}(?:\b|$)",
        re.IGNORECASE | re.MULTILINE,
    )
    return len(pat.findall(str(info_breakpoints_text or "")))


REVERSE_UNSUPPORTED_ERROR_PHRASES: tuple[str, ...] = (
    "process record does not support",
    "target does not support this command",
    "target does not support reverse",
    "does not support reverse",
    "doesn't support reverse",
    "not supported on this architecture",
    "not supported by this target",
    "process record: failed to record execution log",
    "target record-full is not supported",
)


def is_reverse_recording_unsupported_error(console_text: str) -> str | None:
    """Return the matched unsupported-target phrase if GDB genuinely lacks reverse recording, else None."""
    low = str(console_text or "").lower()
    for phrase in REVERSE_UNSUPPORTED_ERROR_PHRASES:
        if phrase in low:
            return phrase
    return None


def verify_ip_changed(before_addr: str, after_addr: str) -> bool:
    """Validate both addresses are hex strings and assert the instruction pointer changed."""
    b_str = str(before_addr or "").strip()
    a_str = str(after_addr or "").strip()
    bm = HEX_ADDR_RE.fullmatch(b_str)
    am = HEX_ADDR_RE.fullmatch(a_str)
    if bm is None or am is None:
        raise AssertionError(f"Invalid hex instruction pointer(s): before={b_str!r}, after={a_str!r}")
    b_val = int(b_str, 16)
    a_val = int(a_str, 16)
    if b_val == a_val:
        raise AssertionError(f"Expected instruction pointer to change, but remained {b_str}")
    return True


def _parse_proc_stat(stat_text: str) -> tuple[str, int] | None:
    """Parse Linux /proc/<pid>/stat into (comm, ppid), safely handling spaces/parens in comm."""
    lparen = stat_text.find("(")
    rparen = stat_text.rfind(")")
    if lparen < 0 or rparen <= lparen:
        return None
    comm = stat_text[lparen + 1 : rparen].strip()
    rest = stat_text[rparen + 2 :].split()
    if len(rest) < 2:
        return None
    try:
        ppid = int(rest[1])
    except ValueError:
        return None
    return comm, ppid


def find_child_debugger_pids(
    parent_pid: int,
    *,
    proc_root: str | Path = "/proc",
    direct_only: bool = True,
) -> list[int]:
    """Return sorted gdb/lldb-dap PIDs spawned under parent_pid (direct children or full subtree)."""
    root = Path(proc_root)
    if not root.is_dir():
        return []

    ppid_map: dict[int, int] = {}
    comm_map: dict[int, str] = {}
    for entry in root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            stat_txt = (entry / "stat").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        parsed = _parse_proc_stat(stat_txt)
        if parsed is None:
            continue
        comm, ppid = parsed
        ppid_map[pid] = ppid
        comm_map[pid] = comm.lower()

    if direct_only:
        candidate_pids = [pid for pid, ppid in ppid_map.items() if ppid == parent_pid]
    else:
        children_by_parent: dict[int, list[int]] = {}
        for pid, ppid in ppid_map.items():
            children_by_parent.setdefault(ppid, []).append(pid)
        candidate_pids = []
        queue = list(children_by_parent.get(parent_pid, ()))
        seen: set[int] = set()
        while queue:
            cur = queue.pop(0)
            if cur in seen:
                continue
            seen.add(cur)
            candidate_pids.append(cur)
            queue.extend(children_by_parent.get(cur, ()))

    matched: list[int] = []
    for pid in candidate_pids:
        comm = comm_map.get(pid, "")
        if comm in DEBUGGER_COMM_NAMES:
            matched.append(pid)
            continue
        # Fallback check argv[0] basename from /proc/<pid>/cmdline
        try:
            raw_cmd = (root / str(pid) / "cmdline").read_bytes()
            argv0 = raw_cmd.split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
            if Path(argv0).name.lower() in DEBUGGER_COMM_NAMES:
                matched.append(pid)
        except OSError:
            pass
    return sorted(set(matched))


def format_debugger_edge_report(rows: Sequence[Mapping[str, Any]]) -> str:
    """Render a compact summary table for Prompt 49 debugger edge-case checks."""
    cols = ("check", "details", "status")
    widths = {c: max(len(c), *(len(str(r.get(c, "-"))) for r in rows)) if rows else len(c) for c in cols}
    header = " | ".join(f"{c:<{widths[c]}}" for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for r in rows:
        lines.append(" | ".join(f"{str(r.get(c, '-')):<{widths[c]}}" for c in cols))
    return "\n".join(lines)


def _is_showing(node: Any) -> bool:
    st = get_state_names(node)
    return "visible" in st and "showing" in st


def _select_bottom_tab(frame: Any, tab_name: str) -> Any:
    for tl in find_all(frame, role="page tab list", max_depth=10):
        tab = find_first(tl, role="page tab", name=tab_name, max_depth=2)
        if tab is not None:
            try:
                invoke_action(tab, "Press")
            except Exception:
                invoke_action(tab)
            time.sleep(0.25)
            return tl
    raise AssertionError(f"Bottom tab {tab_name!r} not found")


def _find_gdb_console_controls(frame: Any) -> tuple[Any, Any, Any]:
    """Switch to GDB Console bottom tab and return (command_edit, execute_btn, output_view)."""
    tl = _select_bottom_tab(frame, "GDB Console")
    parent = getattr(tl, "parent", frame) or frame
    layered = find_first(parent, role="layered pane", max_depth=2)
    scope = (
        next((ch for ch in _safe_children(layered) if _is_showing(ch)), parent)
        if layered is not None
        else parent
    )
    exec_btn = wait_for(
        lambda: find_first(scope, role="button", name="Execute", max_depth=10),
        timeout=5.0,
        description="GDB Console Execute button",
    )
    # Prompt bar holds command QLineEdit as sibling of Execute button
    prompt_bar = getattr(exec_btn, "parent", scope) or scope
    cmd_edit = find_first(prompt_bar, role="text", max_depth=3)
    if cmd_edit is None:
        edits = [n for n in find_all(scope, role="text", max_depth=10) if _is_showing(n) and is_enabled(n)]
        cmd_edit = edits[-1] if edits else None
    if cmd_edit is None:
        raise AssertionError("GDB Console command text input not found")

    # Output stream view is the largest read-only / multi-line text node in scope
    out_candidates = [
        n
        for n in find_all(scope, role="text", max_depth=10)
        if n != cmd_edit and _is_showing(n)
    ]
    output_view = out_candidates[0] if out_candidates else scope
    if len(out_candidates) > 1:
        def _area(node: Any) -> int:
            try:
                e = node.queryComponent().getExtents(0)
                return int(e.width) * int(e.height)
            except Exception:
                return 0
        output_view = max(out_candidates, key=_area)
    return cmd_edit, exec_btn, output_view


def _read_text_tail(node: Any, max_chars: int = 32000) -> str:
    try:
        ti = node.queryText()
        count = int(getattr(ti, "characterCount", 0))
        if count <= 0:
            return ""
        start = max(0, count - max_chars)
        return str(ti.getText(start, count) or "")
    except Exception:
        return ""


def _send_gdb_cmd(frame: Any, command: str, *, wait_s: float = 0.4) -> str:
    cmd_edit, exec_btn, output_view = _find_gdb_console_controls(frame)
    set_text(cmd_edit, command)
    invoke_action(exec_btn, "Press")
    time.sleep(wait_s)
    return _read_text_tail(output_view, max_chars=32000)


def _read_live_pc_hex(frame: Any) -> str:
    """Query the live debugger instruction pointer ($pc) via GDB Console."""
    out = _send_gdb_cmd(frame, "p/x $pc", wait_s=0.35)
    matches = re.findall(r"\$\d+\s*=\s*(0x[0-9a-fA-F]+)", out)
    if matches:
        return matches[-1]
    return parse_disasm_address_header(frame)


def _wait_for_stopped(frame: Any, timeout: float = 12.0) -> str:
    tb = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
    step_over = find_first(tb, role="button", name="Step Over", max_depth=2) if tb else None
    wait_for(
        lambda: step_over is not None and is_enabled(step_over),
        timeout=timeout,
        interval=0.15,
        description="Step Over enabled (debugger paused)",
    )
    return wait_for(
        lambda: parse_disasm_address_header(frame),
        timeout=6.0,
        interval=0.15,
        description="DISASM 0x... address header",
    )


def _find_toolbar_step_into(tb: Any) -> Any:
    btn = find_first(tb, role="button", name="Step Into", max_depth=2)
    if btn is not None:
        return btn
    btn = find_first(tb, role="push button menu", name="Step Into", max_depth=2)
    if btn is not None:
        return btn
    return next(
        (
            n
            for n in find_all(tb, role="push button menu", max_depth=2)
            if find_first(n, role="menu item", name="Step Instruction (stepi)", max_depth=4) is not None
        ),
        None,
    )


def _find_debug_menu_item(frame: Any, item_name: str, *, regex: str | None = None) -> Any:
    mb = find_first(frame, role="menu bar", max_depth=3)
    dbg_menu = find_first(mb, role="menu item", name="Debug", max_depth=2) if mb else None
    if dbg_menu is None:
        raise AssertionError("Debug menu not found in Main Window menu bar")
    if regex is not None:
        act = find_first(dbg_menu, role="menu item", name_regex=regex, max_depth=4)
    else:
        act = find_first(dbg_menu, role="menu item", name=item_name, max_depth=4)
    if act is None:
        raise AssertionError(f"Debug -> {item_name!r} menu item missing")
    return act


def _find_line_bp_x11_windows(pid: int) -> list[str]:
    """Return X11 window IDs owned by pid titled 'Line Breakpoint' (ConditionalBreakpointDialog)."""
    proc = subprocess.run(
        ["xdotool", "search", "--pid", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    out: list[str] = []
    for wid in proc.stdout.split():
        name_p = subprocess.run(
            ["xdotool", "getwindowname", wid],
            capture_output=True,
            text=True,
            check=False,
        )
        if "line breakpoint" in name_p.stdout.lower():
            out.append(wid)
    return out


def _editor_gutter_node_bounds(frame: Any, filename: str) -> tuple[int, int]:
    """Return (abs_x, abs_y) centered on the LineNumberArea gutter of the open filename tab."""
    tab = next(
        (
            t
            for t in find_all(frame, role="page tab", max_depth=10)
            if filename.lower() in _safe_node_name(t).lower() and _is_showing(t)
        ),
        None,
    )
    if tab is None:
        raise AssertionError(f"Editor tab matching {filename!r} not found or not showing")
    tab_bar = getattr(tab, "parent", None)
    tab_widget = getattr(tab_bar, "parent", None) if tab_bar is not None else None
    lp = (
        next((c for c in _safe_children(tab_widget) if _safe_node_role(c) == "layered pane"), None)
        if tab_widget is not None
        else None
    )
    if lp is not None:
        gutter = next(
            (
                sub
                for sub in find_all(lp, max_depth=4)
                if _is_showing(sub)
                and 30 <= int(sub.queryComponent().getExtents(0).width) <= 130
                and int(sub.queryComponent().getExtents(0).height) >= 120
            ),
            None,
        )
        if gutter is not None:
            gext = gutter.queryComponent().getExtents(0)
            return int(gext.x) + 16, int(gext.y) + int(gext.height) // 2
    tb_ext = tab_bar.queryComponent().getExtents(0) if tab_bar is not None else tab.queryComponent().getExtents(0)
    tw_ext = tab_widget.queryComponent().getExtents(0) if tab_widget is not None else tb_ext
    top_y = int(tb_ext.y) + int(tb_ext.height) + 28
    bottom_y = max(top_y + 120, int(tw_ext.y) + int(tw_ext.height) - 10)
    return int(tw_ext.x) + 16, (top_y + bottom_y) // 2


def _read_breakpoints_dock_cells(frame: Any) -> list[str]:
    """Return all non-empty table cell labels from the Breakpoints dock list tree."""
    bp_panel = find_first(frame, role="panel", name="Breakpoints", max_depth=3)
    if bp_panel is None:
        return []
    bp_tree = find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
    if bp_tree is None:
        return []
    return [
        txt
        for c in find_all(bp_tree, role="table cell", max_depth=4)
        if (txt := _safe_node_name(c).strip())
    ]


def _has_line_bp_in_dock(frame: Any, filename: str, target_line: int) -> bool:
    """Return True if Breakpoints dock lists filename:target_line."""
    return count_breakpoints_dock_rows_for_location(_read_breakpoints_dock_cells(frame), filename, target_line) > 0


def _is_logpoint_in_dock(frame: Any, filename: str, target_line: int) -> bool:
    """Return True if Breakpoints dock lists [log] filename:target_line."""
    needle = f"[log] {filename}:{target_line}".lower()
    return any(needle in txt.lower() for txt in _read_breakpoints_dock_cells(frame))


def _find_line_bp_dialog_atspi(app: Any, frame: Any) -> Any | None:
    """Locate ConditionalBreakpointDialog ('Line Breakpoint') exposed directly via AT-SPI2."""
    for d in _find_visible_dialogs(app, frame):
        if "line breakpoint" in _safe_node_name(d).lower():
            return d
        if find_first(d, role="text", name="Breakpoint Condition", max_depth=8) is not None:
            return d
    return None


def _remove_line_bp_via_gutter(
    session: GridLockSession,
    filename: str,
    target_line: int,
) -> None:
    """Remove a regular line BP or logpoint via the gutter context menu and verify removal in Breakpoints dock."""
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


def _gdb_info_breakpoints_latest(frame: Any) -> str:
    """Run `info breakpoints` and return only the output section for this invocation."""
    _, _, out_view = _find_gdb_console_controls(frame)
    before = _read_text_tail(out_view, max_chars=32000)
    after = _send_gdb_cmd(frame, "info breakpoints", wait_s=0.4)
    if after.startswith(before):
        return after[len(before) :]
    # Fallback when buffer scrolled past max_chars: slice from the last header line
    idx = after.rfind("Num     Type")
    return after[idx:] if idx >= 0 else after[-1200:]


def _invoke_async_safe(node: Any, action: str | None = None) -> Any:
    """Invoke an AT-SPI action in a daemon thread, suppressing benign modal-exec D-Bus reply timeouts."""
    import threading

    def _run() -> None:
        try:
            if action is None:
                invoke_action(node)
            else:
                invoke_action(node, action)
        except Exception:
            pass

    thr = threading.Thread(target=_run, daemon=True)
    thr.start()
    return thr


def _x11_windows_for_pid(pid: int) -> list[str]:
    proc = subprocess.run(
        ["xdotool", "search", "--pid", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    return [w.strip() for w in proc.stdout.split() if w.strip()]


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
    """Retry right-click until a new X11 popup window appears, or raise AssertionError on exhaustion."""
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
    """Scroll target_line to center, right-click LineNumberArea via XTEST until popup menu opens, choose Nth item."""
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
    """Insert a one-shot temporary breakpoint (tbreak) via gutter context menu item 'Insert Temporary Breakpoint (tbreak)'."""
    has_bp = _has_line_bp_in_dock(session.frame, filename, target_line)
    # Menu order in createBreakpointContextMenuAtLine:
    # No existing BP: 1=Add Conditional Breakpoint..., 2=Insert Temporary Breakpoint (tbreak)
    # Existing BP:    1=Disable/Enable Breakpoint, 2=Edit Breakpoint / Condition..., 3=Insert Temporary Breakpoint (tbreak)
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
    """Open ConditionalBreakpointDialog ('Line Breakpoint') on filename:target_line and apply or remove it."""
    if remove:
        _remove_line_bp_via_gutter(session, filename, target_line)
        return

    if temporary and not condition and ignore_count is None and logpoint_msg is None:
        _insert_temporary_bp_via_gutter_menu(session, filename, target_line)
        return

    has_bp = _has_line_bp_in_dock(session.frame, filename, target_line)
    # No existing BP: 1=Add Conditional Breakpoint...; Existing BP: 1=Disable, 2=Edit Breakpoint / Condition...
    steps = 2 if has_bp else 1
    _right_click_editor_gutter_at_line(session, filename, target_line, menu_down_steps=steps)

    # Prefer direct AT-SPI2 interaction (Prompt 645 drops Qt::Popup so child controls are accessible directly)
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
    """Install a function-regex breakpoint via Debug -> Break on Function Regex (rbreak)..."""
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


def _create_watchpoint_via_ecc_dialog(session: GridLockSession, expr: str) -> None:
    """Open Execution Control Center -> + New Event Point -> Data watchpoint for expr."""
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
        # Click via XTEST on button extents so modal EventPointEditorDialog::exec() never blocks pyatspi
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
        # Ensure Data watchpoint page is active (Watchpoints nav already selects it, verify combo)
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


def _trigger_jump_via_dialog(session: GridLockSession, target_line: int) -> None:
    """Invoke Debug -> Set Next Statement / Jump... via subprocess helper, enter target_line, confirm hazard if shown."""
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

            # Handle optional follow-up lexical-scope Hazard confirmation if shown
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


def _trigger_force_early_return_via_dialog(session: GridLockSession, return_expr: str = "42") -> None:
    """Invoke Debug -> Force Early Return... via subprocess helper, enter return_expr, and confirm warning modal."""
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
    """Compute an in-bounds screen Y coordinate for target_line_idx using QPlainTextEdit vertical scroll offset."""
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
    """Send an unmodified X11 KeyPress+KeyRelease directly to win_id via libX11 XSendEvent (avoids xdotool Ctrl+F9)."""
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


def _toggle_next_address_bp_via_disasm_ui(session: GridLockSession, current_pc_hex: str) -> str:
    """Right-click the next instruction after current_pc_hex in DisassemblyView and click Toggle Breakpoint (0x...)."""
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
        pass

    # If the first candidate line is scrolled outside the visible viewport, scroll the vertical bar directly via AT-SPI2.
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
                pass
        # Guard against mismatched/stale scrollbar readings when document fits cleanly from line 0.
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
    # Right-click inside the instruction text column (well past the 52px BranchFlowGutter) using popup retry guard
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

    # Read-only QPlainTextEdit::createStandardContextMenu(): Copy (disabled if n_sel==0), Select All, sep, Toggle Breakpoint (0x...)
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


def _read_program_output_text(frame: Any) -> str:
    """Switch to the Program Output bottom tab and return its text contents."""
    tl = _select_bottom_tab(frame, "Program Output")
    parent = getattr(tl, "parent", frame) or frame
    layered = find_first(parent, role="layered pane", max_depth=2)
    scope = (
        next((ch for ch in _safe_children(layered) if _is_showing(ch)), parent)
        if layered is not None
        else parent
    )
    texts = [n for n in find_all(scope, role="text", max_depth=10) if _is_showing(n)]
    return "\n".join(_read_text_tail(n, max_chars=24000) for n in texts)


def _read_variables_focused_rank_text(frame: Any) -> str:
    """Return the currently selected rank text from the Variables dock rank selector combo."""
    var_panel = find_first(frame, role="panel", name="Variables", max_depth=3)
    if var_panel is None:
        return ""
    combo = find_first(var_panel, role="combo box", max_depth=6)
    if combo is None:
        return ""
    name = _safe_node_name(combo).strip()
    if name:
        return name
    for it in find_all(combo, role="list item", max_depth=4):
        if "selected" in get_state_names(it):
            return _safe_node_name(it).strip()
    return ""


def _wait_for_rank1_paused_in_mpi_diag(frame: Any, timeout: float = 12.0) -> str:
    """Verify Rank 1 is paused via MPI Diagnostics Deadlock table or Server Rack tooltip."""
    tl = _select_bottom_tab(frame, "MPI Diagnostics")
    parent = getattr(tl, "parent", frame) or frame

    def _check() -> str | None:
        for tbl in find_all(parent, role="table", max_depth=12):
            if not _is_showing(tbl):
                continue
            cells = [_safe_node_name(c).strip() for c in find_all(tbl, role="table cell", max_depth=4)]
            joined = " | ".join(c for c in cells if c)
            low = joined.lower()
            if ("rank 1" in low or "| 1 |" in low or low.startswith("1 |")) and (
                "paused" in low or "rank1_only_stop" in low
            ):
                return joined
        rack = find_first(frame, role="panel", name="Server Rack", max_depth=4)
        if rack is not None:
            for item in find_all(rack, role="list item", max_depth=6):
                desc = str(getattr(item, "description", "") or "")
                if "rank 1" in desc.lower() and "paused" in desc.lower():
                    return desc
        return None

    return wait_for(
        _check,
        timeout=timeout,
        interval=0.2,
        description="Rank 1 reported PAUSED in MPI Diagnostics / Server Rack",
    )


def _live_prereqs() -> tuple[bool, str]:
    if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
        return False, "Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1"
    try:
        import pyatspi  # noqa: F401
    except Exception as exc:
        return False, f"python3-pyatspi unavailable: {exc}"
    resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not resolved or not Path(resolved).is_file():
        return False, "GridLock binary not found (set GRIDLOCK_BIN or build ../Gridlock)"
    for name in ("c17_demo", "hpc_c_mpi_halo"):
        if not (REPO_ROOT / "build" / "bin" / name).is_file():
            return False, f"Compiled fixture missing: build/bin/{name}"
    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class DebuggerEdgeCasesLiveTests(unittest.TestCase):
    """Live pyatspi GUI E2E suite for Prompt 49 debugger edge cases."""

    gridlock_bin: str = ""

    @classmethod
    def setUpClass(cls) -> None:
        cls.gridlock_bin = str(resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT))

    def test_01_conditional_bp_hit_logpoint_watchpoint_and_stepping_depth(self) -> None:
        """Drive conditional/hit/logpoint/tbreak/rbreak/*0x... BPs, watchpoint, and stepping variants via GridLock UI."""
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to invoke editor gutter and disassembly context menus")
        rows: list[dict[str, Any]] = []
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_dbg_edge_01_") as td:
                ws = Path(td) / "ws"
                cfg = Path(td) / "cfg"
                ws.mkdir(parents=True, exist_ok=True)
                cfg.mkdir(parents=True, exist_ok=True)
                iso_bin = ws / "c17_demo"
                shutil.copy2((REPO_ROOT / "build" / "bin" / "c17_demo").resolve(), iso_bin)

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    target=iso_bin,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                        set_spin_value(spin, 1)

                        _add_function_breakpoint(session.frame, "main")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                        step_out = find_first(tb, role="button", name="Step Out", max_depth=2)
                        step_into = _find_toolbar_step_into(tb)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(step_over)
                        self.assertIsNotNone(step_out)
                        self.assertIsNotNone(step_into)

                        def _continue_and_wait(timeout: float = 12.0) -> str:
                            invoke_action(cont_btn if cont_btn and is_enabled(cont_btn) else run_btn, "Press")
                            time.sleep(0.45)
                            _wait_for_stopped(session.frame, timeout=timeout)
                            return _read_live_pc_hex(session.frame)

                        invoke_action(run_btn, "Press")
                        _wait_for_stopped(session.frame, timeout=12.0)
                        ip_main = _read_live_pc_hex(session.frame)
                        verify_registers_populated(session.frame)
                        verify_call_stack_has_frame(session.frame, "main")

                        # Wait for c/c17/main.c tab to open in editor after hitting main
                        wait_for(
                            lambda: next(
                                (
                                    t
                                    for t in find_all(session.frame, role="page tab", max_depth=10)
                                    if "main.c" in _safe_node_name(t).lower() and _is_showing(t)
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="main.c editor tab opened at main",
                        )

                        # 1. Logpoint at main.c:63 ('LP_STEP={step}') + Conditional BP at main.c:64 ('step == 3') via UI
                        _configure_line_bp_via_dialog(
                            session, "main.c", 63, logpoint_msg="LP_STEP={step}"
                        )
                        _configure_line_bp_via_dialog(
                            session, "main.c", 64, condition="step == 3"
                        )
                        ip_cond = _continue_and_wait(timeout=12.0)
                        verify_ip_changed(ip_main, ip_cond)

                        out_step = _send_gdb_cmd(session.frame, "print step", wait_s=0.45)
                        self.assertRegex(
                            out_step,
                            r"\$\d+\s*=\s*3\b",
                            f"Expected conditional BP stop with step == 3, got: {out_step[-400:]!r}",
                        )
                        prog_out = wait_for(
                            lambda: (
                                txt
                                if "LP_STEP=" in (txt := _read_program_output_text(session.frame))
                                else None
                            ),
                            timeout=5.0,
                            interval=0.15,
                            description="Program Output containing LP_STEP= from UI logpoint",
                        )
                        self.assertRegex(
                            prog_out,
                            r"LP_STEP=[123]",
                            f"Expected formatted logpoint output LP_STEP=<1|2|3>, got: {prog_out[-400:]!r}",
                        )
                        rows.append(
                            {
                                "check": "ui_conditional_bp_and_logpoint",
                                "details": "ConditionalBreakpointDialog main.c:64 (step==3) + logpoint LP_STEP= verified",
                                "status": "PASS",
                            }
                        )

                        # 2. Stepping variants via UI: Step Into -> Force Early Return... -> Step Over -> stepi -> nexti -> Run to Cursor -> Jump...
                        step_into_act = _find_debug_menu_item(session.frame, "Step Into")
                        invoke_action(step_into_act)
                        time.sleep(0.4)
                        _wait_for_stopped(session.frame, timeout=8.0)
                        ip_into = _read_live_pc_hex(session.frame)
                        verify_ip_changed(ip_cond, ip_into)
                        verify_call_stack_has_frame(session.frame, "hash_double_array")

                        _trigger_force_early_return_via_dialog(session, return_expr="42")
                        _wait_for_stopped(session.frame, timeout=8.0)
                        ip_force = _read_live_pc_hex(session.frame)
                        verify_ip_changed(ip_into, ip_force)
                        verify_call_stack_has_frame(session.frame, "main")

                        invoke_action(step_over, "Press")
                        time.sleep(0.35)
                        _wait_for_stopped(session.frame, timeout=8.0)
                        ip_over = _read_live_pc_hex(session.frame)
                        verify_ip_changed(ip_force, ip_over)

                        stepi_act = _find_debug_menu_item(session.frame, "Step Instruction (stepi)")
                        invoke_action(stepi_act)
                        time.sleep(0.35)
                        _wait_for_stopped(session.frame, timeout=8.0)
                        ip_stepi = _read_live_pc_hex(session.frame)
                        verify_ip_changed(ip_over, ip_stepi)

                        nexti_act = _find_debug_menu_item(
                            session.frame,
                            "Step Over Instruction (nexti)",
                            regex=r"^Step Over Instruction \(nexti\)",
                        )
                        invoke_action(nexti_act)
                        time.sleep(0.35)
                        _wait_for_stopped(session.frame, timeout=8.0)
                        ip_nexti = _read_live_pc_hex(session.frame)
                        verify_ip_changed(ip_stepi, ip_nexti)

                        # Remove logpoint (line 63) and conditional BP (line 64) via gutter context menu
                        _remove_line_bp_via_gutter(session, "main.c", 63)
                        _remove_line_bp_via_gutter(session, "main.c", 64)

                        # Run to Cursor -> main.c:61 (watched_counter += step)
                        _go_to_line(session, 61)
                        time.sleep(0.15)
                        rtc_act = _find_debug_menu_item(session.frame, "Run to Cursor")
                        invoke_action(rtc_act)
                        time.sleep(0.45)
                        _wait_for_stopped(session.frame, timeout=10.0)
                        ip_rtc = _read_live_pc_hex(session.frame)
                        verify_ip_changed(ip_nexti, ip_rtc)

                        # Set Next Statement / Jump... -> set tbreak on line 63 so GDB stops right at jump target (0x4007d1)
                        _insert_temporary_bp_via_gutter_menu(session, "main.c", 63)
                        bp_jump_pre = _gdb_info_breakpoints_latest(session.frame)
                        self.assertRegex(
                            bp_jump_pre,
                            r"\bdel\b.*main\.c:63",
                            f"Expected temporary BP at main.c:63 before Jump, got: {bp_jump_pre!r}",
                        )
                        _go_to_line(session, 61)
                        time.sleep(0.15)
                        _trigger_jump_via_dialog(session, target_line=63)
                        _wait_for_stopped(session.frame, timeout=8.0)
                        ip_jump = _read_live_pc_hex(session.frame)
                        verify_ip_changed(ip_rtc, ip_jump)
                        rows.append(
                            {
                                "check": "ui_stepping_variants",
                                "details": f"Into->{ip_into}, ForceRet->{ip_force}, Over->{ip_over}, stepi->{ip_stepi}, nexti->{ip_nexti}, RTC->{ip_rtc}, Jump->{ip_jump}",
                                "status": "PASS",
                            }
                        )

                        # 3. Hit-count (Ignore) BP via ConditionalBreakpointDialog at main.c:61 (Ignore: 2 hits)
                        cur_step_m = re.findall(
                            r"\$\d+\s*=\s*(\d+)\b", _send_gdb_cmd(session.frame, "print step", wait_s=0.35)
                        )
                        self.assertTrue(cur_step_m, "Failed to read current step before hit-count BP")
                        step_before_ign = int(cur_step_m[-1])
                        _configure_line_bp_via_dialog(session, "main.c", 61, ignore_count=2)
                        ip_ign = _continue_and_wait(timeout=12.0)
                        verify_ip_changed(ip_jump, ip_ign)
                        step_after_ign_out = _send_gdb_cmd(session.frame, "print step", wait_s=0.35)
                        expected_ign_step = step_before_ign + 3
                        self.assertRegex(
                            step_after_ign_out,
                            rf"\$\d+\s*=\s*{expected_ign_step}\b",
                            f"Expected ignore_count=2 BP to skip 2 iterations ({step_before_ign} -> {expected_ign_step}), "
                            f"got: {step_after_ign_out[-400:]!r}",
                        )
                        _remove_line_bp_via_gutter(session, "main.c", 61)
                        rows.append(
                            {
                                "check": "ui_hit_count_bp",
                                "details": f"Ignore=2 at main.c:61 advanced step {step_before_ign} -> {expected_ign_step}",
                                "status": "PASS",
                            }
                        )

                        # 4. Temporary BP (tbreak) via gutter context menu at main.c:62 -> auto-deletes after 1 hit
                        _configure_line_bp_via_dialog(session, "main.c", 62, temporary=True)
                        bp_before_tbreak = _gdb_info_breakpoints_latest(session.frame)
                        self.assertRegex(
                            bp_before_tbreak,
                            r"\bdel\b.*main\.c:62",
                            f"Expected temporary (del) breakpoint at main.c:62, got: {bp_before_tbreak!r}",
                        )
                        ip_tbreak = _continue_and_wait(timeout=10.0)
                        verify_ip_changed(ip_ign, ip_tbreak)
                        bp_after_tbreak = _gdb_info_breakpoints_latest(session.frame)
                        self.assertNotRegex(
                            bp_after_tbreak,
                            r"\bdel\b.*main\.c:62",
                            f"Expected temporary BP at main.c:62 auto-deleted after hit, got: {bp_after_tbreak!r}",
                        )
                        rows.append(
                            {
                                "check": "ui_temporary_bp_tbreak",
                                "details": f"tbreak main.c:62 hit at {ip_tbreak} and auto-deleted",
                                "status": "PASS",
                            }
                        )

                        # 5. Regex BP (rbreak) via Debug -> Break on Function Regex (rbreak)... + Step Out
                        _add_rbreak_via_dialog(session, "hash_double_.*")
                        bp_rbreak = _gdb_info_breakpoints_latest(session.frame)
                        self.assertIn(
                            "hash_double_array",
                            bp_rbreak,
                            f"Expected rbreak hash_double_.* to install hash_double_array BP, got: {bp_rbreak!r}",
                        )
                        ip_rbreak = _continue_and_wait(timeout=10.0)
                        verify_ip_changed(ip_tbreak, ip_rbreak)
                        verify_call_stack_has_frame(session.frame, "hash_double_array")

                        invoke_action(step_out, "Press")
                        time.sleep(0.4)
                        _wait_for_stopped(session.frame, timeout=8.0)
                        ip_out = _read_live_pc_hex(session.frame)
                        verify_ip_changed(ip_rbreak, ip_out)
                        rows.append(
                            {
                                "check": "ui_rbreak_regex_bp_and_step_out",
                                "details": f"rbreak hash_double_.* hit at {ip_rbreak} -> Step Out {ip_out}",
                                "status": "PASS",
                            }
                        )

                        # 6. Address BP (*0x...) via DisassemblyView context menu Toggle Breakpoint (0x...)
                        with self.subTest("ui_address_bp_disasm"):
                            addr_bp_hex = _toggle_next_address_bp_via_disasm_ui(session, ip_out)
                            bp_addr_out = _gdb_info_breakpoints_latest(session.frame)
                            addr_norm = hex(int(addr_bp_hex, 16))[2:].lower()
                            self.assertIn(
                                addr_norm,
                                bp_addr_out.lower(),
                                f"Expected address BP {addr_bp_hex} in info breakpoints, got: {bp_addr_out!r}",
                            )
                            ip_addr_hit = _continue_and_wait(timeout=10.0)
                            self.assertEqual(
                                int(ip_addr_hit, 16),
                                int(addr_bp_hex, 16),
                                f"Expected execution to stop at *0x... address BP {addr_bp_hex}, got {ip_addr_hit}",
                            )
                            rows.append(
                                {
                                    "check": "ui_address_bp_disasm",
                                    "details": f"Disassembly Toggle Breakpoint ({addr_bp_hex}) hit at {ip_addr_hit}",
                                    "status": "PASS",
                                }
                            )

                        # 7. Hardware write watchpoint on watched_counter via Execution Control Center dialog
                        with self.subTest("ui_hardware_write_watchpoint"):
                            wc_before_m = re.findall(
                                r"\$\d+\s*=\s*(\d+)\b",
                                _send_gdb_cmd(session.frame, "print watched_counter", wait_s=0.35),
                            )
                            self.assertTrue(wc_before_m, "Failed to read watched_counter before watchpoint")
                            wc_before = int(wc_before_m[-1])
                            _create_watchpoint_via_ecc_dialog(session, "watched_counter")
                            _continue_and_wait(timeout=10.0)
                            out_wp = _send_gdb_cmd(session.frame, "print watched_counter", wait_s=0.45)
                            wc_after_m = re.findall(r"\$\d+\s*=\s*(\d+)\b", out_wp)
                            self.assertTrue(
                                wc_after_m, f"Failed to parse watched_counter after watchpoint: {out_wp[-300:]!r}"
                            )
                            wc_after = int(wc_after_m[-1])
                            self.assertGreater(
                                wc_after,
                                wc_before,
                                f"Expected hardware watchpoint stop with watched_counter > {wc_before}, got {wc_after}",
                            )
                            rows.append(
                                {
                                    "check": "ui_hardware_write_watchpoint",
                                    "details": f"ECC Data watchpoint watched_counter mutated {wc_before} -> {wc_after}",
                                    "status": "PASS",
                                }
                            )
                    finally:
                        _stop_session_if_active(session.frame)

                self.assertEqual(find_child_debugger_pids(session.pid, direct_only=False), [])
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        print("\n" + format_debugger_edge_report(rows))

    def test_02_mpi_differential_grid_and_auto_focus_rank(self) -> None:
        """Verify 2-rank MPI DifferentialGrid divergence and auto_focus_stopped_rank true vs false behavior."""
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_dbg_edge_02_") as td:
            ws = Path(td) / "ws"
            cfg = Path(td) / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            iso_mpi = ws / "hpc_c_mpi_halo"
            shutil.copy2((REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo").resolve(), iso_mpi)
            atomic_write_text(cfg / "config.toml", "schema_version = 1\n\n[debugger]\nauto_focus_stopped_rank = true\n")

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws,
                target=iso_mpi,
                extra_args=["--ranks", "2", "--config-dir", str(cfg)],
                timeout=15.0,
            ) as session:
                try:
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    _add_function_breakpoint(session.frame, "main")

                    # Add 'rank' watch expression in DifferentialGrid (Watch dock)
                    watch_panel = find_first(session.frame, role="panel", name="Watch", max_depth=3)
                    watch_edit = find_first(watch_panel, role="text", name="Watch expression", max_depth=6)
                    add_watch = find_first(watch_panel, role="button", name="+ Watch", max_depth=6)
                    watch_table = find_first(watch_panel, role="table", name="Watch expressions", max_depth=6)
                    self.assertIsNotNone(watch_edit)
                    self.assertIsNotNone(add_watch)
                    self.assertIsNotNone(watch_table)
                    set_text(watch_edit, "rank")
                    invoke_action(add_watch, "Press")

                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                    invoke_action(run_btn, "Press")
                    _wait_for_stopped(session.frame, timeout=18.0)

                    # Advance both ranks past MPI_Comm_rank (line 35) to MPI_Barrier (line 70)
                    _send_gdb_cmd(session.frame, "break mpi_halo.c:70", wait_s=0.4)
                    invoke_action(cont_btn if cont_btn and is_enabled(cont_btn) else run_btn, "Press")
                    time.sleep(0.8)
                    _wait_for_stopped(session.frame, timeout=15.0)

                    # Verify DifferentialGrid (Watch expressions) displays divergent values '0' and '1'
                    def _divergent_ranks_shown() -> list[str] | None:
                        cells = [
                            _safe_node_name(c).strip()
                            for c in find_all(watch_table, role="table cell", max_depth=4)
                        ]
                        non_empty = [c for c in cells if c]
                        if "0" in non_empty and "1" in non_empty:
                            return non_empty
                        return None

                    watch_cells = wait_for(
                        _divergent_ranks_shown,
                        timeout=10.0,
                        interval=0.25,
                        description="DifferentialGrid showing divergent rank values 0 and 1",
                    )

                    verify_call_stack_has_frame(session.frame, "main")
                    _assert_frame_responsive(session.frame)
                finally:
                    _stop_session_if_active(session.frame)

            rows.append(
                {
                    "check": "mpi_differential_grid_divergent_rank",
                    "details": f"2-rank Watch grid cells={watch_cells[:8]}",
                    "status": "PASS",
                }
            )

            # Part B: Verify auto_focus_stopped_rank = true switches focus to Rank 1, while false keeps Rank 0
            mpicc = shutil.which("mpicc")
            if not mpicc:
                for cand in ("/usr/lib64/openmpi/bin/mpicc", "/usr/lib64/mpich/bin/mpicc"):
                    if Path(cand).is_file():
                        mpicc = cand
                        break
            self.assertIsNotNone(mpicc, "mpicc is required to build disposable 2-rank auto_focus_stopped_rank fixture")

            af_src = ws / "rank1_focus_helper.c"
            af_bin = ws / "rank1_focus_helper"
            af_src.write_text(
                "#include <mpi.h>\n"
                "volatile int r1_marker = 0;\n"
                "__attribute__((noinline)) void rank1_only_stop(int rank) {\n"
                "    r1_marker = rank + 100;\n"
                "}\n"
                "int main(int argc, char **argv) {\n"
                "    MPI_Init(&argc, &argv);\n"
                "    int rank = 0;\n"
                "    MPI_Comm_rank(MPI_COMM_WORLD, &rank);\n"
                "    if (rank == 1) {\n"
                "        rank1_only_stop(rank);\n"
                "    }\n"
                "    MPI_Barrier(MPI_COMM_WORLD);\n"
                "    MPI_Finalize();\n"
                "    return 0;\n"
                "}\n",
                encoding="utf-8",
            )
            comp = subprocess.run([str(mpicc), "-g", "-O0", str(af_src), "-o", str(af_bin)], capture_output=True, text=True)
            self.assertEqual(comp.returncode, 0, f"mpicc compile failed: {comp.stderr}")

            for af_enabled in (True, False):
                cfg_af = Path(td) / f"cfg_af_{'true' if af_enabled else 'false'}"
                cfg_af.mkdir(parents=True, exist_ok=True)
                atomic_write_text(
                    cfg_af / "config.toml",
                    f"schema_version = 1\n\n[debugger]\nauto_focus_stopped_rank = {'true' if af_enabled else 'false'}\n",
                )
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    target=af_bin,
                    extra_args=["--ranks", "2", "--config-dir", str(cfg_af)],
                    timeout=15.0,
                ) as af_sess:
                    try:
                        tb = find_first(af_sess.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        _add_function_breakpoint(af_sess.frame, "main")
                        _add_function_breakpoint(af_sess.frame, "rank1_only_stop")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        invoke_action(run_btn, "Press")
                        _wait_for_stopped(af_sess.frame, timeout=18.0)

                        initial_rank_lbl = wait_for(
                            lambda: (
                                txt
                                if "rank 0" in (txt := _read_variables_focused_rank_text(af_sess.frame)).lower()
                                else None
                            ),
                            timeout=6.0,
                            interval=0.15,
                            description="Variables dock initially focused on Rank 0",
                        )
                        self.assertIn("rank 0", initial_rank_lbl.lower())

                        # Wait until both ranks settle at main and Continue is enabled
                        wait_for(
                            lambda: cont_btn is not None and is_enabled(cont_btn),
                            timeout=6.0,
                            interval=0.1,
                            description="Continue enabled with both ranks stopped at main",
                        )
                        time.sleep(0.8)

                        # Continue all ranks: Rank 0 blocks in MPI_Barrier (Running), Rank 1 hits rank1_only_stop
                        invoke_action(cont_btn, "Press")
                        if af_enabled:
                            focused_after = wait_for(
                                lambda: (
                                    txt
                                    if "rank 1" in (txt := _read_variables_focused_rank_text(af_sess.frame)).lower()
                                    else None
                                ),
                                timeout=14.0,
                                interval=0.2,
                                description="auto_focus_stopped_rank=true switched focus to Rank 1",
                            )
                            self.assertIn("rank 1", focused_after.lower())
                            def _rank1_call_stack_ready() -> bool:
                                try:
                                    verify_call_stack_has_frame(af_sess.frame, "rank1_only_stop")
                                    return True
                                except AssertionError:
                                    return False

                            wait_for(
                                _rank1_call_stack_ready,
                                timeout=6.0,
                                interval=0.15,
                                description="Call Stack updated to rank1_only_stop after Rank 1 focus switch",
                            )
                            rows.append(
                                {
                                    "check": "auto_focus_stopped_rank_true",
                                    "details": f"{initial_rank_lbl} -> {focused_after} (Call Stack: rank1_only_stop)",
                                    "status": "PASS",
                                }
                            )
                        else:
                            diag_info = _wait_for_rank1_paused_in_mpi_diag(af_sess.frame, timeout=14.0)
                            time.sleep(0.5)
                            focused_after = _read_variables_focused_rank_text(af_sess.frame)
                            self.assertIn(
                                "rank 0",
                                focused_after.lower(),
                                f"Expected auto_focus_stopped_rank=false to keep Rank 0 focused while Rank 1 stopped "
                                f"({diag_info!r}), got {focused_after!r}",
                            )
                            rows.append(
                                {
                                    "check": "auto_focus_stopped_rank_false",
                                    "details": f"Rank 1 paused while focus remained {focused_after}",
                                    "status": "PASS",
                                }
                            )
                    finally:
                        _stop_session_if_active(af_sess.frame)

                self.assertEqual(find_child_debugger_pids(af_sess.pid, direct_only=False), [])

        print("\n" + format_debugger_edge_report(rows))

    def test_03_reverse_stepping_record_history(self) -> None:
        """Enable Record Execution History, step forward, verify Back and Reverse Continue (Rev) IP revert."""
        with tempfile.TemporaryDirectory(prefix="gl_dbg_edge_03_") as td:
            ws = Path(td) / "ws"
            cfg = Path(td) / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            iso_bin = ws / "c17_demo"
            shutil.copy2((REPO_ROOT / "build" / "bin" / "c17_demo").resolve(), iso_bin)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws,
                target=iso_bin,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
            ) as session:
                try:
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    set_spin_value(find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2), 1)
                    _add_function_breakpoint(session.frame, "main")

                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                    rec_chk = find_first(tb, role="check box", name="Record Execution History", max_depth=2)
                    back_btn = find_first(tb, role="button", name="Back", max_depth=2)
                    rev_btn = find_first(tb, role="button", name="Rev", max_depth=2)
                    self.assertIsNotNone(rec_chk, "Main Toolbar missing Record Execution History toggle")
                    self.assertIsNotNone(back_btn, "Main Toolbar missing Back (reverse step) button")
                    self.assertIsNotNone(rev_btn, "Main Toolbar missing Rev (Reverse Continue) button")

                    invoke_action(run_btn, "Press")
                    _wait_for_stopped(session.frame, timeout=12.0)
                    ip0 = _read_live_pc_hex(session.frame)

                    if not is_checked(rec_chk):
                        invoke_action(rec_chk, "Press")
                    wait_for(
                        lambda: is_enabled(back_btn) and is_enabled(rev_btn),
                        timeout=5.0,
                        interval=0.1,
                        description="Back and Rev buttons enabled after Record Execution History",
                    )

                    # Step forward two lines so Back reverts ip2 -> ip1 and Rev runs back to main (ip0)
                    invoke_action(step_over, "Press")
                    time.sleep(0.5)
                    _wait_for_stopped(session.frame, timeout=8.0)
                    ip1 = _read_live_pc_hex(session.frame)
                    verify_ip_changed(ip0, ip1)

                    invoke_action(step_over, "Press")
                    time.sleep(0.5)
                    _wait_for_stopped(session.frame, timeout=8.0)
                    ip2 = _read_live_pc_hex(session.frame)
                    verify_ip_changed(ip1, ip2)

                    # 1. Reverse Step Over (Back)
                    invoke_action(back_btn, "Press")
                    time.sleep(0.8)
                    _wait_for_stopped(session.frame, timeout=8.0)
                    ip_back = _read_live_pc_hex(session.frame)
                    if ip_back == ip2:
                        _, _, out_view = _find_gdb_console_controls(session.frame)
                        log_txt = _read_text_tail(out_view, max_chars=8000)
                        unsupported = is_reverse_recording_unsupported_error(log_txt)
                        if unsupported is not None:
                            self.skipTest(f"GDB reverse recording unsupported on host ({unsupported}; ip={ip2})")
                    verify_ip_changed(ip2, ip_back)

                    # 2. Reverse Continue (Rev) back to earlier main breakpoint (ip0)
                    self.assertTrue(is_enabled(rev_btn), "Expected Rev (Reverse Continue) button enabled")
                    invoke_action(rev_btn, "Press")
                    time.sleep(0.8)
                    _wait_for_stopped(session.frame, timeout=8.0)
                    ip_rev = _read_live_pc_hex(session.frame)
                    if ip_rev == ip_back:
                        _, _, out_view = _find_gdb_console_controls(session.frame)
                        log_txt = _read_text_tail(out_view, max_chars=8000)
                        unsupported = is_reverse_recording_unsupported_error(log_txt)
                        if unsupported is not None:
                            self.skipTest(f"GDB reverse continue unsupported on host ({unsupported}; ip={ip_back})")
                    verify_ip_changed(ip_back, ip_rev)
                    self.assertEqual(
                        int(ip_rev, 16),
                        int(ip0, 16),
                        f"Expected Reverse Continue (Rev) to stop at earlier main breakpoint {ip0}, got {ip_rev}",
                    )
                    rows = [
                        {
                            "check": "reverse_stepping_and_reverse_continue",
                            "details": f"{ip0} -> {ip1} -> {ip2} -> Back {ip_back} -> Rev {ip_rev}",
                            "status": "PASS",
                        }
                    ]
                    print("\n" + format_debugger_edge_report(rows))
                finally:
                    _stop_session_if_active(session.frame)

    def test_04_high_volume_250_breakpoints_and_clear_all(self) -> None:
        """Load 250 breakpoints via batch GDB script, verify responsiveness, then delete all cleanly."""
        with tempfile.TemporaryDirectory(prefix="gl_dbg_edge_04_") as td:
            ws = Path(td) / "ws"
            cfg = Path(td) / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            iso_bin = ws / "c17_demo"
            shutil.copy2((REPO_ROOT / "build" / "bin" / "c17_demo").resolve(), iso_bin)

            bulk_list = generate_bulk_breakpoints_list(count=250, prefix="c17_bulk_")
            self.assertEqual(len(bulk_list), 250)
            # Write a GDB batch script installing 250 pending breakpoints safely (set breakpoint pending on)
            gdb_batch = Path(td) / "bulk_250_bps.gdb"
            gdb_batch.write_text(
                "set breakpoint pending on\n"
                + "".join(f"break {sym}\n" for sym in bulk_list),
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws,
                target=iso_bin,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
            ) as session:
                try:
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    set_spin_value(find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2), 1)
                    _add_function_breakpoint(session.frame, "main")

                    invoke_action(find_first(tb, role="button", name="Run", max_depth=2), "Press")
                    _wait_for_stopped(session.frame, timeout=12.0)

                    # Source 250 breakpoints and confirm GDB reports the 250th bulk breakpoint while GridLock stays responsive
                    _send_gdb_cmd(session.frame, f"source {gdb_batch}", wait_s=1.2)
                    info_out = _send_gdb_cmd(session.frame, "info breakpoints 251", wait_s=0.5)
                    self.assertIn("c17_bulk_250", info_out, f"Expected 250th bulk breakpoint installed in GDB: {info_out[-400:]!r}")
                    _assert_frame_responsive(session.frame)

                    # Clear all breakpoints cleanly and confirm zero breakpoints remain
                    _send_gdb_cmd(session.frame, "set confirm off", wait_s=0.2)
                    _send_gdb_cmd(session.frame, "delete breakpoints", wait_s=0.5)
                    after_out = _send_gdb_cmd(session.frame, "info breakpoints", wait_s=0.4)
                    self.assertIn("No breakpoints", after_out[-600:], f"Expected all breakpoints cleared: {after_out[-300:]!r}")
                    _assert_frame_responsive(session.frame)
                finally:
                    _stop_session_if_active(session.frame)

        rows = [
            {
                "check": "high_volume_250_breakpoints_clear",
                "details": "250 breakpoints sourced -> UI responsive -> cleared cleanly",
                "status": "PASS",
            }
        ]
        print("\n" + format_debugger_edge_report(rows))

    def test_05_mid_session_gdb_sigkill_crash_recovery(self) -> None:
        """SIGKILL child gdb mid-session, assert GridLock stays alive/responsive, then start a clean new session."""
        with tempfile.TemporaryDirectory(prefix="gl_dbg_edge_05_") as td:
            ws = Path(td) / "ws"
            cfg = Path(td) / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            iso_bin = ws / "c17_demo"
            shutil.copy2((REPO_ROOT / "build" / "bin" / "c17_demo").resolve(), iso_bin)

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws,
                target=iso_bin,
                extra_args=["--config-dir", str(cfg)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                try:
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    set_spin_value(find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2), 1)
                    _add_function_breakpoint(session.frame, "main")

                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    invoke_action(run_btn, "Press")
                    _wait_for_stopped(session.frame, timeout=12.0)

                    # Find ONLY child gdb PID(s) spawned by this GridLockSession and SIGKILL them
                    gdb_pids = wait_for(
                        lambda: pids if (pids := find_child_debugger_pids(session.pid, direct_only=False)) else None,
                        timeout=5.0,
                        description="child gdb PID under GridLockSession",
                    )
                    for gpid in gdb_pids:
                        os.kill(gpid, signal.SIGKILL)

                    # Verify killed gdb PIDs exit and GridLock stays alive & responsive (zero segfault/hang)
                    wait_for(
                        lambda: not any(p in find_child_debugger_pids(session.pid, direct_only=False) for p in gdb_pids),
                        timeout=5.0,
                        description="SIGKILLed gdb PIDs reaped",
                    )
                    time.sleep(0.5)
                    self.assertIsNone(session.proc.poll(), "GridLock must NOT crash when child gdb dies via SIGKILL")
                    _assert_frame_responsive(session.frame)

                    # Ensure session resets cleanly and start a brand-new debug session
                    _stop_session_if_active(session.frame)
                    time.sleep(0.4)
                    invoke_action(run_btn, "Press")
                    ip_recovered = _wait_for_stopped(session.frame, timeout=12.0)
                    verify_registers_populated(session.frame)
                    new_gdb_pids = find_child_debugger_pids(session.pid, direct_only=False)
                    self.assertTrue(new_gdb_pids, "Expected a fresh child gdb PID on restarted session")
                    self.assertNotEqual(new_gdb_pids, gdb_pids, "Restarted session must use a fresh gdb PID")
                finally:
                    _stop_session_if_active(session.frame)

            wait_for(
                lambda: find_child_debugger_pids(session.pid, direct_only=False) == [],
                timeout=5.0,
                description="zero leftover child gdb PIDs after Stop Session",
            )

        rows = [
            {
                "check": "mid_session_gdb_sigkill_recovery",
                "details": f"killed gdb {gdb_pids} -> recovered fresh gdb {new_gdb_pids} at {ip_recovered}",
                "status": "PASS",
            }
        ]
        print("\n" + format_debugger_edge_report(rows))

    def test_06_conditional_bp_dialog_atspi_f9_and_no_duplicate_bp(self) -> None:
        """Verify Prompt 645: ConditionalBreakpointDialog AT-SPI2 exposure, F9 remove from condition edit, and zero duplicate BPs."""
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to trigger gutter context menu and F9 keypress")
        rows: list[dict[str, Any]] = []
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_dbg_edge_06_") as td:
                ws = Path(td) / "ws"
                cfg = Path(td) / "cfg"
                ws.mkdir(parents=True, exist_ok=True)
                cfg.mkdir(parents=True, exist_ok=True)
                iso_bin = ws / "c17_demo"
                shutil.copy2((REPO_ROOT / "build" / "bin" / "c17_demo").resolve(), iso_bin)

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    target=iso_bin,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        set_spin_value(find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2), 1)
                        _add_function_breakpoint(session.frame, "main")
                        invoke_action(find_first(tb, role="button", name="Run", max_depth=2), "Press")
                        _wait_for_stopped(session.frame, timeout=12.0)

                        wait_for(
                            lambda: next(
                                (
                                    t
                                    for t in find_all(session.frame, role="page tab", max_depth=10)
                                    if "main.c" in _safe_node_name(t).lower() and _is_showing(t)
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="main.c editor tab open for Prompt 645 check",
                        )

                        # 1. Open ConditionalBreakpointDialog on fresh line main.c:62 (no pre-existing BP)
                        self.assertEqual(
                            count_breakpoints_dock_rows_for_location(
                                _read_breakpoints_dock_cells(session.frame), "main.c", 62
                            ),
                            0,
                        )
                        _right_click_editor_gutter_at_line(session, "main.c", 62, menu_down_steps=1)
                        dlg = wait_for(
                            lambda: _find_line_bp_dialog_atspi(session.app, session.frame),
                            timeout=5.0,
                            interval=0.08,
                            description="ConditionalBreakpointDialog exposed via AT-SPI2 (not Qt::Popup)",
                        )
                        cond_edit = find_first(dlg, role="text", name="Breakpoint Condition", max_depth=8)
                        ign_spin = find_first(dlg, role="spin button", name="Ignore Hit Count", max_depth=8)
                        tmp_chk = find_first(dlg, role="check box", name="Temporary (one-shot tbreak)", max_depth=8)
                        lp_chk = find_first(dlg, role="check box", name="Logpoint", max_depth=8) or find_first(
                            dlg, role="check box", name="Logpoint:", max_depth=8
                        )
                        rem_btn = find_first(dlg, role="button", name="Remove Breakpoint (F9)", max_depth=8)
                        done_btn = find_first(dlg, role="button", name="Done", max_depth=8)
                        cancel_btn = find_first(dlg, role="button", name="Cancel", max_depth=8)
                        for label, ctrl in (
                            ("Breakpoint Condition", cond_edit),
                            ("Ignore Hit Count", ign_spin),
                            ("Temporary (one-shot tbreak)", tmp_chk),
                            ("Logpoint", lp_chk),
                            ("Remove Breakpoint (F9)", rem_btn),
                            ("Done", done_btn),
                            ("Cancel", cancel_btn),
                        ):
                            self.assertIsNotNone(ctrl, f"ConditionalBreakpointDialog AT-SPI2 missing control {label!r}")
                        rows.append(
                            {
                                "check": "p645_dialog_atspi_exposure",
                                "details": "Line Breakpoint dialog exposes all 7 child controls in AT-SPI2",
                                "status": "PASS",
                            }
                        )

                        # 2. Set condition on fresh line -> Done -> assert exact 1 dock row & 1 GDB BP (no duplicate)
                        set_text(cond_edit, "step == 2")
                        invoke_action(done_btn, "Press")
                        wait_for(
                            lambda: _find_line_bp_dialog_atspi(session.app, session.frame) is None,
                            timeout=4.0,
                            interval=0.08,
                            description="Line Breakpoint dialog closed after Done",
                        )
                        time.sleep(0.45)

                        dock_cells = _read_breakpoints_dock_cells(session.frame)
                        dock_count = count_breakpoints_dock_rows_for_location(dock_cells, "main.c", 62)
                        gdb_bps = _gdb_info_breakpoints_latest(session.frame)
                        gdb_count = count_gdb_breakpoints_for_location(gdb_bps, "main.c", 62)
                        with self.subTest("p645_dock_single_row"):
                            self.assertEqual(
                                dock_count,
                                1,
                                f"Expected exactly 1 Breakpoints dock row for main.c:62, got {dock_count} ({dock_cells!r})",
                            )
                        with self.subTest("p645_gdb_single_conditional_bp"):
                            self.assertIn(
                                "step == 2",
                                gdb_bps,
                                f"Expected condition 'step == 2' on GDB breakpoint:\n{gdb_bps}",
                            )
                            self.assertEqual(
                                gdb_count,
                                1,
                                f"Expected exactly 1 GDB breakpoint for main.c:62 (zero duplicate BP), "
                                f"got {gdb_count}:\n{gdb_bps}",
                            )
                        rows.append(
                            {
                                "check": "p645_zero_duplicate_bp",
                                "details": f"fresh-line conditional BP dock_rows={dock_count}, gdb_bps={gdb_count}",
                                "status": "PASS" if (dock_count == 1 and gdb_count == 1) else "FAIL",
                            }
                        )

                        # 3. Reopen Edit Breakpoint / Condition... -> focus m_conditionEdit -> press F9 -> removes & closes
                        with self.subTest("p645_f9_remove_from_condition_edit"):
                            _right_click_editor_gutter_at_line(session, "main.c", 62, menu_down_steps=2)
                            dlg2 = wait_for(
                                lambda: _find_line_bp_dialog_atspi(session.app, session.frame),
                                timeout=5.0,
                                interval=0.08,
                                description="Line Breakpoint dialog reopened for F9 test",
                            )
                            cond_edit2 = find_first(dlg2, role="text", name="Breakpoint Condition", max_depth=8)
                            self.assertIsNotNone(cond_edit2)
                            try:
                                cond_edit2.queryComponent().grabFocus()
                            except Exception:
                                pass
                            time.sleep(0.1)
                            # Also click inside cond_edit2 via its AT-SPI extents to ensure X11 focus on m_conditionEdit
                            import pyatspi  # type: ignore[import-not-found]

                            cext = cond_edit2.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                            pop_wins = _find_line_bp_x11_windows(session.pid)
                            self.assertTrue(pop_wins, "Expected X11 window for open Line Breakpoint dialog")
                            pw = pop_wins[-1]
                            if cext.x > 0 and cext.y > 0 and cext.width > 0 and cext.height > 0:
                                dext = dlg2.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                if dext.width > 0 and dext.height > 0:
                                    rx = max(4, min(int(dext.width) - 4, int(cext.x + cext.width // 2) - int(dext.x)))
                                    ry = max(4, min(int(dext.height) - 4, int(cext.y + cext.height // 2) - int(dext.y)))
                                    subprocess.run(["xdotool", "windowactivate", "--sync", pw], check=False)
                                    time.sleep(0.08)
                                    subprocess.run(["xdotool", "mousemove", "--window", pw, "--sync", str(rx), str(ry)], check=False)
                                    time.sleep(0.06)
                                    subprocess.run(["xdotool", "click", "1"], check=False)
                                    time.sleep(0.1)
                            # Send pure unmodified XK_F9 (0xFFC6, state=0) via XSendEvent so xdotool does not
                            # synthesize Control_L+F9 (which collides with KDE Plasma Expose = Ctrl+F9).
                            _x11_send_keysym(int(pw), 0xFFC6, state=0)
                            wait_for(
                                lambda: _find_line_bp_dialog_atspi(session.app, session.frame) is None
                                and len(_find_line_bp_x11_windows(session.pid)) == 0,
                                timeout=4.0,
                                interval=0.08,
                                description="Line Breakpoint dialog closed after F9 while m_conditionEdit focused",
                            )
                            wait_for(
                                lambda: count_breakpoints_dock_rows_for_location(
                                    _read_breakpoints_dock_cells(session.frame), "main.c", 62
                                )
                                == 0,
                                timeout=4.0,
                                interval=0.1,
                                description="main.c:62 removed from Breakpoints dock after F9",
                            )
                            gdb_after_f9 = _gdb_info_breakpoints_latest(session.frame)
                            self.assertEqual(
                                count_gdb_breakpoints_for_location(gdb_after_f9, "main.c", 62),
                                0,
                                f"Expected 0 GDB breakpoints for main.c:62 after F9 removal:\n{gdb_after_f9}",
                            )
                            rows.append(
                                {
                                    "check": "p645_f9_remove_from_condition_edit",
                                    "details": "F9 while Breakpoint Condition focused closed dialog & removed main.c:62",
                                    "status": "PASS",
                                }
                            )
                    finally:
                        _stop_session_if_active(session.frame)

                self.assertEqual(find_child_debugger_pids(session.pid, direct_only=False), [])
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        print("\n" + format_debugger_edge_report(rows))


if __name__ == "__main__":
    unittest.main()
