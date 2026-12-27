"""Helper utilities for e2e/debugger/test_gui_debugger_edge_cases.py."""

from __future__ import annotations

import os
import re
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
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _find_visible_dialogs,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    HEX_ADDR_RE,
    parse_disasm_address_header,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


DEBUGGER_COMM_NAMES: frozenset[str] = frozenset({"gdb", "lldb-dap", "lldb"})


def generate_bulk_breakpoints_list(
    count: int = 250,
    *,
    prefix: str = "bp_sym_",
) -> list[str]:
    """Generate `count` unique breakpoint descriptors for bulk breakpoint stress
    testing.
    """
    n = max(1, int(count))
    return [f"{prefix}{i}" for i in range(1, n + 1)]


def gutter_remove_menu_step(is_logpoint: bool) -> int:
    """Return 1-based Down-arrow menu step for Remove Breakpoint / Remove
    Timepoint/Logpoint in gutter menu.
    """
    # createGutterTimepointOrLogpointMenuAtLine:
    # 1=Edit in ECC, 2=Open Timing/Hit Log, 3=Edit Logpoint Message...,
    # 4=Toggle Enabled, 5=Remove Timepoint / Logpoint
    # createBreakpointContextMenuAtLine (existing BP):
    # 1=Disable/Enable Breakpoint, 2=Edit Breakpoint / Condition..., 3=Insert
    # Temporary Breakpoint, 4=Remove Breakpoint
    return 5 if is_logpoint else 4


def count_breakpoints_dock_rows_for_location(
    cell_texts: Sequence[str],
    filename: str,
    line: int,
) -> int:
    """Count Breakpoints dock row cells matching filename:line (including [log]
    entries, excluding prefix lines).
    """
    pat = re.compile(rf"(?:^|\s|\[log\]\s*){re.escape(filename)}:{int(line)}(?:\b|$)", re.IGNORECASE)
    return sum(1 for txt in cell_texts if pat.search(str(txt or "").strip()))


def count_gdb_breakpoints_for_location(
    info_breakpoints_text: str,
    filename: str,
    line: int,
) -> int:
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
    """Return the matched unsupported-target phrase if GDB genuinely lacks reverse
    recording, else None.
    """
    low = str(console_text or "").lower()
    for phrase in REVERSE_UNSUPPORTED_ERROR_PHRASES:
        if phrase in low:
            return phrase
    return None


def verify_ip_changed(before_addr: str, after_addr: str) -> bool:
    """Validate both addresses are hex strings and assert the instruction pointer
    changed.
    """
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
    """Parse Linux /proc/<pid>/stat into (comm, ppid), safely handling
    spaces/parens in comm.
    """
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
    """Return sorted gdb/lldb-dap PIDs spawned under parent_pid (direct children
    or full subtree).
    """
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
            # Best-effort AT-SPI2/UI probe; continue on transient error.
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
    """Switch to GDB Console bottom tab and return (command_edit, execute_btn,
    output_view).
    """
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

    # Output stream view is the largest read-only / multi-line text node in
    # scope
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


def _find_debug_menu_item(
    frame: Any,
    item_name: str,
    *,
    regex: str | None = None,
) -> Any:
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
    """Return X11 window IDs owned by pid titled 'Line Breakpoint'
    (ConditionalBreakpointDialog).
    """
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
    """Return (abs_x, abs_y) centered on the LineNumberArea gutter of the open
    filename tab.
    """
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
    """Locate ConditionalBreakpointDialog ('Line Breakpoint') exposed directly via
    AT-SPI2.
    """
    for d in _find_visible_dialogs(app, frame):
        if "line breakpoint" in _safe_node_name(d).lower():
            return d
        if find_first(d, role="text", name="Breakpoint Condition", max_depth=8) is not None:
            return d
    return None


def _gdb_info_breakpoints_latest(frame: Any) -> str:
    """Run `info breakpoints` and return only the single latest table block for
    this invocation.
    """
    _, _, out_view = _find_gdb_console_controls(frame)
    before = _read_text_tail(out_view, max_chars=32000)
    after = _send_gdb_cmd(frame, "info breakpoints", wait_s=0.4)
    delta = after[len(before) :] if after.startswith(before) else after
    # Slice from the last table header so dual console streams (raw MI + [Rank 0])
    # do not duplicate the same single GDB breakpoint table.
    idx = delta.rfind("Num     Type")
    if idx >= 0:
        return delta[idx:]
    return delta if after.startswith(before) else after[-1200:]


def _invoke_async_safe(node: Any, action: str | None = None) -> Any:
    """Invoke an AT-SPI action in a daemon thread, suppressing benign modal-exec
    D-Bus reply timeouts.
    """
    import threading

    def _run() -> None:
        try:
            if action is None:
                invoke_action(node)
            else:
                invoke_action(node, action)
        except Exception:
            # Best-effort AT-SPI2/UI probe; continue on transient error.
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
    """Return the currently selected rank text from the Variables dock rank
    selector combo.
    """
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


def _wait_for_rank1_paused_in_mpi_diag(
    frame: Any,
    timeout: float = 12.0,
) -> str:
    """Verify Rank 1 is paused via MPI Diagnostics Deadlock table or Server Rack
    tooltip.
    """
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
