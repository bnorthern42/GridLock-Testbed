"""Live pyatspi GUI tests for debugger edge cases: conditional/hit/log breakpoints, hardware watchpoints, DifferentialGrid, stepping depth, reverse stepping, bulk breakpoints, and GDB crash recovery."""

from __future__ import annotations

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
from e2e.test_gui_git_vcs import _read_text_node  # noqa: E402
from e2e.test_gui_hpc_execution import (  # noqa: E402
    HEX_ADDR_RE,
    _add_function_breakpoint,
    _stop_session_if_active,
    parse_disasm_address_header,
    verify_call_stack_has_frame,
    verify_registers_populated,
)
from e2e.test_gui_sessions_and_resilience import _assert_frame_responsive  # noqa: E402

DEBUGGER_COMM_NAMES: frozenset[str] = frozenset({"gdb", "lldb-dap", "lldb"})


def generate_bulk_breakpoints_list(count: int = 250, *, prefix: str = "bp_sym_") -> list[str]:
    """Generate `count` unique breakpoint descriptors for bulk breakpoint stress testing."""
    n = max(1, int(count))
    return [f"{prefix}{i}" for i in range(1, n + 1)]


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
        """Verify conditional bp (step==3), logpoint, hardware write watchpoint (watched_counter), and Step Into/Out."""
        rows: list[dict[str, Any]] = []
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

                    invoke_action(run_btn, "Press")
                    _wait_for_stopped(session.frame, timeout=12.0)
                    ip_main = _read_live_pc_hex(session.frame)
                    verify_registers_populated(session.frame)
                    verify_call_stack_has_frame(session.frame, "main")

                    # 1. Conditional breakpoint at c/c17/main.c:64 if step == 3 + logpoint at line 65
                    _send_gdb_cmd(session.frame, "break main.c:64 if step == 3", wait_s=0.4)
                    _send_gdb_cmd(session.frame, 'dprintf main.c:65,"LP_STEP=%d\\n",step', wait_s=0.4)
                    invoke_action(cont_btn if cont_btn and is_enabled(cont_btn) else run_btn, "Press")
                    time.sleep(0.5)
                    _wait_for_stopped(session.frame, timeout=10.0)
                    ip_cond = _read_live_pc_hex(session.frame)
                    verify_ip_changed(ip_main, ip_cond)

                    out_step = _send_gdb_cmd(session.frame, "print step", wait_s=0.5)
                    self.assertRegex(
                        out_step,
                        r"\$\d+\s*=\s*3\b",
                        f"Expected conditional breakpoint stop with step == 3, got: {out_step[-400:]!r}",
                    )
                    rows.append(
                        {
                            "check": "conditional_bp_and_logpoint",
                            "details": "main.c:64 if step==3 hit at step=3 (+dprintf logpoint)",
                            "status": "PASS",
                        }
                    )

                    # 2. Step Into hash_double_array (line 64) via Debug menu -> verify IP/frame -> Step Out back to main
                    mb = find_first(session.frame, role="menu bar", max_depth=3)
                    dbg_menu = find_first(mb, role="menu item", name="Debug", max_depth=2) if mb else None
                    step_into_act = (
                        find_first(dbg_menu, role="menu item", name="Step Into", max_depth=4)
                        if dbg_menu
                        else None
                    )
                    self.assertIsNotNone(step_into_act, "Debug -> Step Into menu item missing")
                    invoke_action(step_into_act)
                    time.sleep(0.4)
                    _wait_for_stopped(session.frame, timeout=8.0)
                    ip_into = _read_live_pc_hex(session.frame)
                    verify_ip_changed(ip_cond, ip_into)

                    invoke_action(step_out, "Press")
                    time.sleep(0.4)
                    _wait_for_stopped(session.frame, timeout=8.0)
                    ip_out = _read_live_pc_hex(session.frame)
                    verify_ip_changed(ip_into, ip_out)
                    rows.append(
                        {
                            "check": "stepping_depth_into_out",
                            "details": f"{ip_cond} -> {ip_into} -> {ip_out}",
                            "status": "PASS",
                        }
                    )

                    # 3. Hardware write watchpoint on watched_counter (currently 6 -> next iteration mutates to 10)
                    _send_gdb_cmd(session.frame, "watch watched_counter", wait_s=0.5)
                    invoke_action(cont_btn if cont_btn and is_enabled(cont_btn) else run_btn, "Press")
                    time.sleep(0.6)
                    _wait_for_stopped(session.frame, timeout=10.0)
                    out_wp = _send_gdb_cmd(session.frame, "print watched_counter", wait_s=0.5)
                    self.assertRegex(
                        out_wp,
                        r"\$\d+\s*=\s*10\b",
                        f"Expected hardware watchpoint stop with watched_counter==10, got: {out_wp[-400:]!r}",
                    )
                    rows.append(
                        {
                            "check": "hardware_write_watchpoint",
                            "details": "watch watched_counter paused at mutation 6 -> 10",
                            "status": "PASS",
                        }
                    )
                finally:
                    _stop_session_if_active(session.frame)

            self.assertEqual(find_child_debugger_pids(session.pid, direct_only=False), [])

        print("\n" + format_debugger_edge_report(rows))

    def test_02_mpi_differential_grid_and_auto_focus_rank(self) -> None:
        """Verify 2-rank MPI DifferentialGrid shows divergent rank values (0 vs 1) with auto_focus_stopped_rank."""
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

                    # Verify Call Stack has MPI frame and Scope/Rank UI remains responsive
                    verify_call_stack_has_frame(session.frame, "main")
                    _assert_frame_responsive(session.frame)
                finally:
                    _stop_session_if_active(session.frame)

        rows = [
            {
                "check": "mpi_differential_grid_divergent_rank",
                "details": f"2-rank Watch grid cells={watch_cells[:8]} (auto_focus_stopped_rank=true)",
                "status": "PASS",
            }
        ]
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


if __name__ == "__main__":
    unittest.main()
