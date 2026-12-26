"""Live pyatspi functional GUI validation for Signals & Catchpoints, Process Checkpoints, Tracepoints, and Timepoints."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Sequence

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
    _safe_node_name,
    resolve_gridlock_bin,
)
from e2e.test_gui_execution_center import (  # noqa: E402
    _close_ecc_dialog,
    _exercise_showing_controls,
)
from e2e.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
    verify_call_stack_has_frame,
)
from e2e.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
    _snapshot_child_pids,
    detect_child_orphans,
)

INTERACTIVE_ROLES: frozenset[str] = frozenset(
    {"page tab", "button", "check box", "text", "combo box", "spin button", "table", "tree", "list"}
)


def _safe_role(node: Any) -> str:
    try:
        return str(node.getRoleName() or "").strip().lower()
    except Exception:
        return ""


def verify_catchpoint_entry_present(container: Any, token: str) -> list[str]:
    """Verify a catchpoint or signal row matching token (case-insensitive) appears in container."""
    if container is None:
        raise AssertionError("Catchpoint/signal container is None")
    needle = str(token or "").strip().lower()
    if not needle:
        raise ValueError("token must not be empty")

    cells = find_all(container, role="table cell", max_depth=6)
    if not cells:
        cells = find_all(container, role="list item", max_depth=6)
    texts = [_safe_node_name(c).strip() for c in cells if _safe_node_name(c).strip()]
    matched = [t for t in texts if needle in t.lower()]
    if not matched:
        raise AssertionError(
            f"Expected catchpoint/signal entry matching {token!r}, but none found (sample: {texts[:12]})"
        )
    return matched


def discover_timepoint_actions(command_names: Sequence[str]) -> dict[str, list[str]]:
    """Classify discovered command/action names matching timepoint, tracepoint, or checkpoint."""
    result: dict[str, list[str]] = {
        "timepoint": [],
        "tracepoint": [],
        "checkpoint": [],
        "all": [],
    }
    for raw in command_names:
        name = str(raw or "").strip()
        if not name:
            continue
        low = name.lower()
        hit = False
        for key in ("timepoint", "tracepoint", "checkpoint"):
            if key in low:
                result[key].append(name)
                hit = True
        if hit:
            result["all"].append(name)
    return result


GDB_INT_RE = re.compile(r"\$\d+\s*=\s*(-?\d+)")


def parse_gdb_int_value(gdb_output: str) -> int | None:
    """Return the last integer value printed by GDB '$N = <int>' in gdb_output."""
    matches = GDB_INT_RE.findall(str(gdb_output or ""))
    return int(matches[-1]) if matches else None


def detect_catchpoint_stop_reason(text: str, expected_tokens: Sequence[str]) -> bool:
    """Return True when any expected catchpoint/signal stop token appears case-insensitively."""
    low = str(text or "").lower()
    return any(str(tok).strip().lower() in low for tok in expected_tokens if str(tok).strip())


def parse_gdb_info_handle_flags(gdb_output: str, signal_name: str) -> dict[str, bool] | None:
    """Parse GDB `info handle <SIGNAL>` row into {'stop': bool, 'print': bool, 'pass': bool}."""
    pat = re.compile(
        rf"^\s*{re.escape(signal_name)}\s+(Yes|No)\s+(Yes|No)\s+(Yes|No)\b",
        re.IGNORECASE | re.MULTILINE,
    )
    matches = list(pat.finditer(str(gdb_output or "")))
    if not matches:
        return None
    m = matches[-1]
    return {
        "stop": m.group(1).lower() == "yes",
        "print": m.group(2).lower() == "yes",
        "pass": m.group(3).lower() == "yes",
    }


def _toggle_table_cell_checkbox(cell: Any, desired: bool) -> None:
    """Toggle a Qt::ItemIsUserCheckable QTableWidgetItem cell via AT-SPI action or relative cell extents."""
    import pyatspi  # type: ignore[import-not-found]

    if ("checked" in get_state_names(cell)) == desired:
        return
    for act in ("Toggle", "Press", "Click", "Activate"):
        try:
            invoke_action(cell, act)
            if ("checked" in get_state_names(cell)) == desired:
                return
        except Exception:
            continue
    # Fallback: click the exact AT-SPI cell center relative to the cell's own bounding box
    if shutil.which("xdotool"):
        ext = cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        if ext.width > 0 and ext.height > 0:
            # Qt draws the check indicator near the left/center of the compact column cell
            cx = int(ext.x + max(8, min(14, ext.width // 2)))
            cy = int(ext.y + ext.height // 2)
            subprocess.run(["xdotool", "mousemove", str(cx), str(cy), "click", "1"], check=False)
            time.sleep(0.15)
            if ("checked" in get_state_names(cell)) == desired:
                return
            cx_mid = int(ext.x + ext.width // 2)
            subprocess.run(["xdotool", "mousemove", str(cx_mid), str(cy), "click", "1"], check=False)
            time.sleep(0.15)
    wait_for(
        lambda: ("checked" in get_state_names(cell)) == desired,
        timeout=2.5,
        interval=0.05,
        description=f"table cell checked state == {desired}",
    )


def _set_signal_disposition_via_ui(
    session: GridLockSession,
    sig_name: str,
    *,
    stop: bool,
    print_sig: bool,
    pass_to_app: bool,
) -> None:
    """Open Signals & Catchpoints -> Signal Disposition Matrix, filter sig_name, and toggle Stop/Print/Pass."""
    sig_dlg, sig_h = _open_menu_dialog(
        session.app,
        session.frame,
        session.pid,
        "Debug",
        "Signals & Catchpoints...",
        title_contains="Signal",
        timeout=6.0,
        retries=2,
    )
    try:
        mat_tab = find_first(sig_dlg, role="page tab", name="Signal Disposition Matrix", max_depth=12)
        if mat_tab is None:
            raise AssertionError("Signal Disposition Matrix tab missing in Signals & Catchpoints dialog")
        invoke_action(mat_tab, "Press")
        time.sleep(0.15)

        filt_edit = wait_for(
            lambda: find_first(sig_dlg, role="text", max_depth=12),
            timeout=4.0,
            interval=0.08,
            description="Signal Disposition filter input",
        )
        set_text(filt_edit, sig_name)
        time.sleep(0.2)

        sig_tbl = wait_for(
            lambda: next(
                (
                    t
                    for t in find_all(sig_dlg, role="table", max_depth=12)
                    if "showing" in get_state_names(t)
                ),
                None,
            ),
            timeout=4.0,
            interval=0.08,
            description="Signal Disposition Matrix table",
        )
        ti = sig_tbl.queryTable()
        target_row = -1
        for r in range(int(ti.nRows)):
            c0 = ti.getAccessibleAt(r, 0)
            if c0 is not None and _safe_node_name(c0).strip().upper() == sig_name.upper():
                target_row = r
                break
        if target_row < 0:
            raise AssertionError(f"Signal {sig_name!r} row not found in Signal Disposition Matrix table")

        for col_idx, desired in ((1, stop), (2, print_sig), (3, pass_to_app)):
            cell = ti.getAccessibleAt(target_row, col_idx)
            if cell is None:
                raise AssertionError(f"Signal {sig_name!r} row {target_row} col {col_idx} cell missing")
            _toggle_table_cell_checkbox(cell, desired)
        time.sleep(0.25)
        _dismiss_dialogs(session.app, session.frame)
    finally:
        _finish_helper(sig_h)


def format_catchpoint_timepoint_report(rows: Sequence[dict[str, Any]]) -> str:
    """Render an aligned summary table: feature | controls_found | action_verified | status."""
    cols = ("feature", "controls_found", "action_verified", "status")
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


def _count_interactive(root: Any) -> int:
    return sum(1 for n in find_all(root, max_depth=12) if _safe_role(n) in INTERACTIVE_ROLES)


def _live_prereqs() -> tuple[bool, str]:
    try:
        import pyatspi  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False, "python3-pyatspi is not installed"

    gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
    if not gridlock_bin or not Path(gridlock_bin).is_file() or not os.access(gridlock_bin, os.X_OK):
        return False, f"GRIDLOCK_BIN not found or not executable ({gridlock_bin or 'unset'})"

    c17_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
    if not c17_bin.is_file() or not os.access(c17_bin, os.X_OK):
        return False, f"Compiled C17 fixture missing: {c17_bin}"

    return True, ""


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiCatchpointsAndTimepointsLive(unittest.TestCase):
    """Live AT-SPI2 functional validation of catchpoints, signals, checkpoints, tracepoints, and timepoints."""

    def test_signals_catchpoints_checkpoints_and_timepoints(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()
        rows: list[dict[str, Any]] = []

        with tempfile.TemporaryDirectory(prefix="gridlock-cp-tp-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            tgt = ws_dir / "c17_demo"
            shutil.copy2(REPO_ROOT / "build" / "bin" / "c17_demo", tgt)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                target=tgt,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                try:
                    # Pause live session at main so GDB catchpoint and CoW checkpoint actions are live
                    _add_function_breakpoint(session.frame, "main")
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb, "Main Toolbar not found")
                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                    self.assertIsNotNone(run_btn, "Run button not found")
                    self.assertIsNotNone(step_over, "Step Over button not found")
                    invoke_action(run_btn)
                    wait_for(
                        lambda: is_enabled(step_over) and verify_call_stack_has_frame(session.frame, "main"),
                        timeout=15.0,
                        interval=0.2,
                        description="c17_demo execution paused at main",
                    )

                    # 1. Debug -> Signals & Catchpoints...
                    sig_dlg, sig_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Debug",
                        "Signals & Catchpoints...",
                        title_contains="Signal",
                        timeout=6.0,
                        retries=2,
                    )
                    try:
                        sig_ctrl_count = _count_interactive(sig_dlg)
                        self.assertGreaterEqual(sig_ctrl_count, 10)

                        # Verify Signal Disposition Matrix contains SIGUSR1 and tolerates valid/invalid filters
                        sig_tables = [
                            t for t in find_all(sig_dlg, role="table", max_depth=12) if "showing" in get_state_names(t)
                        ]
                        self.assertGreater(len(sig_tables), 0, "Expected showing signal matrix table")
                        verify_catchpoint_entry_present(sig_tables[0], "SIGUSR1")

                        sig_filter = next(
                            (
                                e
                                for e in find_all(sig_dlg, role="text", max_depth=12)
                                if "showing" in get_state_names(e) and "editable" in get_state_names(e)
                            ),
                            None,
                        )
                        if sig_filter is not None:
                            set_text(sig_filter, "SIGUSR1")
                            time.sleep(0.1)
                            set_text(sig_filter, "__invalid_sig_999__")
                            time.sleep(0.1)
                            set_text(sig_filter, "")
                            time.sleep(0.1)

                        # Switch to Catchpoints tab and add a live C++ throw catchpoint
                        cp_tab = find_first(sig_dlg, role="page tab", name="Catchpoints", max_depth=12)
                        self.assertIsNotNone(cp_tab, "Catchpoints tab not found")
                        invoke_action(cp_tab, "Press")
                        add_cpp_btn = wait_for(
                            lambda: (
                                b
                                if (b := find_first(sig_dlg, role="button", name="Add C++ Catchpoint", max_depth=12))
                                is not None
                                and "showing" in get_state_names(b)
                                else None
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="Add C++ Catchpoint button showing",
                        )
                        self.assertTrue(is_enabled(add_cpp_btn))
                        invoke_action(add_cpp_btn, "Press")

                        def _find_throw_catchpoint() -> list[str] | None:
                            showing_tables = [
                                t
                                for t in find_all(sig_dlg, role="table", max_depth=12)
                                if "showing" in get_state_names(t)
                            ]
                            for tbl in showing_tables:
                                try:
                                    return verify_catchpoint_entry_present(tbl, "throw")
                                except AssertionError:
                                    continue
                            return None

                        cp_hits = wait_for(
                            _find_throw_catchpoint,
                            timeout=5.0,
                            interval=0.15,
                            description="Added C++ throw catchpoint in Catchpoints table",
                        )

                        # Toggle mmap syscall checkbox and restore; verify invalid syscall input does not crash
                        mmap_chk = find_first(sig_dlg, role="check box", name="mmap", max_depth=12)
                        self.assertIsNotNone(mmap_chk, "mmap syscall checkbox missing")
                        before_mmap = is_checked(mmap_chk)
                        invoke_action(mmap_chk, "Press")
                        wait_for(
                            lambda: is_checked(mmap_chk) != before_mmap,
                            timeout=2.0,
                            interval=0.05,
                            description="mmap checkbox toggled",
                        )
                        invoke_action(mmap_chk, "Press")
                        wait_for(
                            lambda: is_checked(mmap_chk) == before_mmap,
                            timeout=2.0,
                            interval=0.05,
                            description="mmap checkbox restored",
                        )

                        syscall_edit = find_first(
                            sig_dlg, role="text", name="Linux Syscall Catchpoints", max_depth=12
                        )
                        if syscall_edit is not None and "editable" in get_state_names(syscall_edit):
                            set_text(syscall_edit, "!@#invalid_syscall_999")
                            time.sleep(0.1)
                            set_text(syscall_edit, "")

                        rows.append(
                            {
                                "feature": "Signals & Catchpoints",
                                "controls_found": sig_ctrl_count,
                                "action_verified": f"SIGUSR1 verified; added catchpoint ({cp_hits[0]}); mmap toggled",
                                "status": "PASS",
                            }
                        )
                        _dismiss_dialogs(session.app, session.frame)
                    finally:
                        _finish_helper(sig_helper)

                    _assert_frame_responsive(session.frame)

                    # 2. Debug -> Process Checkpoints... (live while paused at main)
                    chk_dlg, chk_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Debug",
                        "Process Checkpoints...",
                        title_contains="Checkpoint",
                        timeout=6.0,
                        retries=2,
                    )
                    try:
                        chk_ctrl_count = _count_interactive(chk_dlg)
                        create_btn = find_first(
                            chk_dlg, role="button", name="Create CoW Checkpoint (Ctrl+Shift+K)", max_depth=12
                        )
                        refresh_btn = find_first(chk_dlg, role="button", name="Rescan & Refresh", max_depth=12)
                        proc_chk = find_first(chk_dlg, role="check box", name="Show /proc Details", max_depth=12)
                        self.assertIsNotNone(create_btn, "Create CoW Checkpoint button missing")
                        self.assertTrue(
                            is_enabled(create_btn),
                            "Expected Create CoW Checkpoint button enabled while paused at main",
                        )

                        if proc_chk is not None and is_enabled(proc_chk):
                            before_proc = is_checked(proc_chk)
                            invoke_action(proc_chk, "Press")
                            time.sleep(0.1)
                            if is_checked(proc_chk) != before_proc:
                                invoke_action(proc_chk, "Press")
                                time.sleep(0.1)

                        chk_edits = [
                            e
                            for e in find_all(chk_dlg, role="text", max_depth=12)
                            if "editable" in get_state_names(e) and "showing" in get_state_names(e)
                        ]
                        if chk_edits:
                            set_text(chk_edits[0], "e2e_cp1")
                        invoke_action(create_btn, "Press")
                        time.sleep(0.4)
                        if refresh_btn is not None and is_enabled(refresh_btn):
                            invoke_action(refresh_btn, "Press")
                            time.sleep(0.2)
                        if chk_edits:
                            set_text(chk_edits[0], "")

                        rows.append(
                            {
                                "feature": "Process Checkpoints",
                                "controls_found": chk_ctrl_count,
                                "action_verified": "Enabled while paused; CoW checkpoint & Rescan invoked cleanly",
                                "status": "PASS",
                            }
                        )
                        _dismiss_dialogs(session.app, session.frame)
                    finally:
                        _finish_helper(chk_helper)

                    # 3. Command Palette discovery for timepoint / tracepoint / checkpoint
                    pal_dlg, pal_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "View",
                        "Command Palette...",
                        title_contains="Search Everywhere",
                        timeout=6.0,
                        retries=2,
                    )
                    try:
                        pl = find_first(pal_dlg, role="list", max_depth=6)
                        all_cmds = (
                            [_safe_node_name(i).strip() for i in find_all(pl, role="list item", max_depth=2)]
                            if pl is not None
                            else []
                        )
                        discovered = discover_timepoint_actions(all_cmds)
                        self.assertGreater(
                            len(discovered["checkpoint"]),
                            0,
                            "Expected at least one checkpoint entry in Command Palette",
                        )
                        esc_btn = find_first(pal_dlg, role="button", name="ESC", max_depth=6)
                        if esc_btn is not None:
                            invoke_action(esc_btn)
                        else:
                            _dismiss_dialogs(session.app, session.frame)
                    finally:
                        _finish_helper(pal_helper)

                    for kind in ("timepoint", "tracepoint"):
                        if discovered[kind]:
                            rows.append(
                                {
                                    "feature": f"Command Palette ({kind})",
                                    "controls_found": len(discovered[kind]),
                                    "action_verified": ", ".join(discovered[kind]),
                                    "status": "PASS",
                                }
                            )
                        else:
                            rows.append(
                                {
                                    "feature": f"Command Palette ({kind})",
                                    "controls_found": 0,
                                    "action_verified": f"SKIP: no standalone '{kind}' command in Command Palette",
                                    "status": "SKIP",
                                }
                            )

                    # 4. Execution Control Center -> Timepoints, Tracepoints, Checkpoints sections
                    ecc_dlg, ecc_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Debug",
                        "Execution Control Center...",
                        title_contains="Execution Control",
                        timeout=6.0,
                        retries=2,
                    )
                    try:
                        ecc_btns = find_all(ecc_dlg, role="button", max_depth=10)
                        for sec_keyword, sec_title in (
                            ("timepoints", "ECC Timepoints"),
                            ("tracepoints", "ECC Tracepoints"),
                            ("checkpoints", "ECC Checkpoints"),
                        ):
                            sec_btn = next(
                                (b for b in ecc_btns if sec_keyword in _safe_node_name(b).lower()),
                                None,
                            )
                            if sec_btn is None:
                                rows.append(
                                    {
                                        "feature": sec_title,
                                        "controls_found": 0,
                                        "action_verified": f"SKIP: '{sec_keyword}' section absent in ECC",
                                        "status": "SKIP",
                                    }
                                )
                                continue
                            invoke_action(sec_btn, "Press")
                            time.sleep(0.1)
                            found_ct, ex_ct, _ = _exercise_showing_controls(ecc_dlg)
                            rows.append(
                                {
                                    "feature": sec_title,
                                    "controls_found": found_ct,
                                    "action_verified": f"Section opened; exercised {ex_ct} showing control(s)",
                                    "status": "PASS",
                                }
                            )
                        _close_ecc_dialog(session.app, session.frame, ecc_dlg)
                    finally:
                        _finish_helper(ecc_helper)

                    _assert_frame_responsive(session.frame)
                finally:
                    _stop_session_if_active(session.frame)

        print(
            f"\n[catchpoints_timepoints] Validation Summary:\n{format_catchpoint_timepoint_report(rows)}\n",
            flush=True,
        )
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")

    def test_02_live_sigusr1_cpp_throw_and_mmap_catchpoints(self) -> None:
        """Against a disposable C++ helper, actually hit mmap catchpoint, raise SIGUSR1, and catch C++ throw."""
        cxx = shutil.which("g++") or shutil.which("c++") or shutil.which("clang++")
        if not cxx:
            self.skipTest("No C++ compiler available to build disposable catchpoint helper")

        from e2e.test_gui_debugger_edge_cases import _send_gdb_cmd, _wait_for_stopped

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        helper_cpp = """#include <csignal>
#include <stdexcept>
#include <sys/mman.h>

volatile int cp_state = 111;
volatile sig_atomic_t got_usr1 = 0;

static void on_usr1(int) { got_usr1 = 1; }

__attribute__((noinline)) void stage_mmap() {
    void* p = mmap(nullptr, 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p && p != MAP_FAILED) {
        munmap(p, 4096);
    }
}

__attribute__((noinline)) void stage_sigusr1() {
    std::signal(SIGUSR1, on_usr1);
    std::raise(SIGUSR1);
}

__attribute__((noinline)) void stage_throw() {
    try {
        throw std::runtime_error("e2e_catch_exc");
    } catch (const std::runtime_error&) {
        cp_state += 1;
    }
}

int main() {
    stage_mmap();
    stage_sigusr1();
    stage_throw();
    return (got_usr1 && cp_state >= 112) ? 0 : 1;
}
"""
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-catch-live-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir()
                cfg.mkdir()
                src = ws / "catch_helper.cpp"
                src.write_text(helper_cpp, encoding="utf-8")
                bin_path = ws / "catch_helper"
                comp = subprocess.run([cxx, "-g", "-O0", str(src), "-o", str(bin_path)], capture_output=True, text=True)
                self.assertEqual(comp.returncode, 0, f"Compile failed: {comp.stderr}")

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    target=bin_path,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb)
                        spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                        if spin is not None:
                            set_spin_value(spin, 1)

                        _add_function_breakpoint(session.frame, "main")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(cont_btn)
                        invoke_action(run_btn)
                        _wait_for_stopped(session.frame, timeout=15.0)

                        # 1. Arm mmap syscall catchpoint via Signals & Catchpoints dialog
                        sig_dlg, sig_h = _open_menu_dialog(
                            session.app,
                            session.frame,
                            session.pid,
                            "Debug",
                            "Signals & Catchpoints...",
                            title_contains="Signal",
                            timeout=6.0,
                            retries=2,
                        )
                        try:
                            cp_tab = find_first(sig_dlg, role="page tab", name="Catchpoints", max_depth=12)
                            self.assertIsNotNone(cp_tab)
                            invoke_action(cp_tab, "Press")
                            mmap_chk = wait_for(
                                lambda: find_first(sig_dlg, role="check box", name="mmap", max_depth=12),
                                timeout=4.0,
                                interval=0.1,
                                description="mmap catchpoint checkbox",
                            )
                            if not is_checked(mmap_chk):
                                invoke_action(mmap_chk, "Press")
                                wait_for(lambda: is_checked(mmap_chk), timeout=2.0, interval=0.05, description="mmap checked")
                            add_sys = find_first(sig_dlg, role="button", name="Add Syscall Catchpoint", max_depth=12)
                            self.assertIsNotNone(add_sys, "Add Syscall Catchpoint button missing")
                            invoke_action(add_sys, "Press")
                            time.sleep(0.25)
                            _dismiss_dialogs(session.app, session.frame)
                        finally:
                            _finish_helper(sig_h)

                        # 2. Continue -> hit real mmap syscall catchpoint
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.4)
                        _wait_for_stopped(session.frame, timeout=12.0)
                        mmap_out = _send_gdb_cmd(session.frame, "bt 4", wait_s=0.35)
                        self.assertTrue(
                            detect_catchpoint_stop_reason(mmap_out, ("mmap", "stage_mmap", "syscall")),
                            f"Expected live mmap catchpoint stop, got: {mmap_out[-400:]!r}",
                        )

                        # Clear mmap catchpoint, then toggle SIGUSR1 Stop/Print/Pass directly in Signal Disposition UI
                        _send_gdb_cmd(session.frame, "delete 2", wait_s=0.25)

                        _set_signal_disposition_via_ui(
                            session, "SIGUSR1", stop=True, print_sig=True, pass_to_app=False
                        )
                        h_nopass = parse_gdb_info_handle_flags(
                            _send_gdb_cmd(session.frame, "info handle SIGUSR1", wait_s=0.35), "SIGUSR1"
                        )
                        self.assertEqual(
                            h_nopass,
                            {"stop": True, "print": True, "pass": False},
                            f"Expected SIGUSR1 Stop=Yes/Print=Yes/Pass=No after UI toggle, got {h_nopass!r}",
                        )

                        _set_signal_disposition_via_ui(
                            session, "SIGUSR1", stop=True, print_sig=True, pass_to_app=True
                        )
                        h_pass = parse_gdb_info_handle_flags(
                            _send_gdb_cmd(session.frame, "info handle SIGUSR1", wait_s=0.35), "SIGUSR1"
                        )
                        self.assertEqual(
                            h_pass,
                            {"stop": True, "print": True, "pass": True},
                            f"Expected SIGUSR1 Stop=Yes/Print=Yes/Pass=Yes after UI toggle, got {h_pass!r}",
                        )

                        # 3. Continue -> hit real SIGUSR1 signal stop configured via UI matrix
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.4)
                        _wait_for_stopped(session.frame, timeout=12.0)
                        sig_out = _send_gdb_cmd(session.frame, "bt 4", wait_s=0.35)
                        self.assertTrue(
                            detect_catchpoint_stop_reason(sig_out, ("sigusr1", "raise", "stage_sigusr1")),
                            f"Expected live SIGUSR1 stop, got: {sig_out[-400:]!r}",
                        )

                        # 4. Arm C++ throw catchpoint via Signals & Catchpoints dialog and Continue -> hit __cxa_throw
                        sig_dlg2, sig_h2 = _open_menu_dialog(
                            session.app,
                            session.frame,
                            session.pid,
                            "Debug",
                            "Signals & Catchpoints...",
                            title_contains="Signal",
                            timeout=6.0,
                            retries=2,
                        )
                        try:
                            cp_tab2 = find_first(sig_dlg2, role="page tab", name="Catchpoints", max_depth=12)
                            self.assertIsNotNone(cp_tab2)
                            invoke_action(cp_tab2, "Press")
                            add_cpp = wait_for(
                                lambda: find_first(sig_dlg2, role="button", name="Add C++ Catchpoint", max_depth=12),
                                timeout=4.0,
                                interval=0.1,
                                description="Add C++ Catchpoint button",
                            )
                            invoke_action(add_cpp, "Press")
                            time.sleep(0.25)
                            _dismiss_dialogs(session.app, session.frame)
                        finally:
                            _finish_helper(sig_h2)

                        invoke_action(cont_btn, "Press")
                        time.sleep(0.4)
                        _wait_for_stopped(session.frame, timeout=12.0)
                        throw_out = _send_gdb_cmd(session.frame, "bt 4", wait_s=0.35)
                        self.assertTrue(
                            detect_catchpoint_stop_reason(throw_out, ("__cxa_throw", "throw", "stage_throw")),
                            f"Expected live C++ throw catchpoint stop, got: {throw_out[-400:]!r}",
                        )
                    finally:
                        _stop_session_if_active(session.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")

    def test_03_live_cow_checkpoint_create_restore_and_delete(self) -> None:
        """Create a live CoW checkpoint, mutate memory, Restore (roll back) proving state reverts, then Delete."""
        cxx = shutil.which("g++") or shutil.which("c++") or shutil.which("clang++")
        if not cxx:
            self.skipTest("No C++ compiler available to build disposable checkpoint helper")
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to click Checkpoint table Restore/Delete buttons")

        import pyatspi  # type: ignore[import-not-found]
        from e2e.test_gui_debugger_edge_cases import _send_gdb_cmd, _wait_for_stopped
        from e2e.test_gui_sessions_and_resilience import _find_visible_dialogs

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()

        helper_cpp = """volatile int cp_state = 111;

__attribute__((noinline)) void stage_mutate() {
    cp_state = 999;
}

__attribute__((noinline)) void stage_after_mutate() {
    cp_state += 1;
}

int main() {
    stage_mutate();
    stage_after_mutate();
    return (cp_state == 1000) ? 0 : 1;
}
"""
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-cow-live-") as tmp:
                root = Path(tmp).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir()
                cfg.mkdir()
                src = ws / "cow_helper.cpp"
                src.write_text(helper_cpp, encoding="utf-8")
                bin_path = ws / "cow_helper"
                comp = subprocess.run([cxx, "-g", "-O0", str(src), "-o", str(bin_path)], capture_output=True, text=True)
                self.assertEqual(comp.returncode, 0, f"Compile failed: {comp.stderr}")

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws,
                    target=bin_path,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb)
                        spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                        if spin is not None:
                            set_spin_value(spin, 1)

                        _add_function_breakpoint(session.frame, "main")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(cont_btn)
                        invoke_action(run_btn)
                        _wait_for_stopped(session.frame, timeout=15.0)

                        val_init = parse_gdb_int_value(_send_gdb_cmd(session.frame, "print cp_state", wait_s=0.35))
                        self.assertEqual(val_init, 111, f"Expected initial cp_state == 111 at main, got {val_init}")

                        # 1. Create a live CoW checkpoint at main (cp_state == 111)
                        chk_dlg, chk_h = _open_menu_dialog(
                            session.app,
                            session.frame,
                            session.pid,
                            "Debug",
                            "Process Checkpoints...",
                            title_contains="Checkpoint",
                            timeout=6.0,
                            retries=2,
                        )
                        try:
                            create_btn = find_first(
                                chk_dlg, role="button", name="Create CoW Checkpoint (Ctrl+Shift+K)", max_depth=12
                            )
                            self.assertIsNotNone(create_btn)
                            # Invoke asynchronously via AT-SPI2 so modal Safety Confirmation does not block
                            create_thr = threading.Thread(
                                target=lambda: invoke_action(create_btn, "Press"), daemon=True
                            )
                            create_thr.start()

                            def _cp_created_or_confirm() -> bool:
                                for d in _find_visible_dialogs(session.app, session.frame):
                                    if "safety" in _safe_node_name(d).lower():
                                        yb = find_first(d, role="button", name="Yes", max_depth=6)
                                        if yb is not None and is_enabled(yb):
                                            invoke_action(yb, "Press")
                                            return False
                                tbl = find_first(chk_dlg, role="table", max_depth=10)
                                return tbl is not None and len(find_all(tbl, role="table cell", max_depth=3)) >= 6

                            wait_for(
                                _cp_created_or_confirm,
                                timeout=6.0,
                                interval=0.15,
                                description="CoW checkpoint row populated in CheckpointDialog table",
                            )
                            create_thr.join(timeout=2.0)
                            _dismiss_dialogs(session.app, session.frame)
                        finally:
                            _finish_helper(chk_h)

                        # 2. Advance past stage_mutate() -> cp_state becomes 999
                        _add_function_breakpoint(session.frame, "stage_after_mutate")
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.35)
                        _wait_for_stopped(session.frame, timeout=12.0)
                        val_mut = parse_gdb_int_value(_send_gdb_cmd(session.frame, "print cp_state", wait_s=0.35))
                        self.assertEqual(val_mut, 999, f"Expected mutated cp_state == 999, got {val_mut}")

                        def _click_cp_table_action(dlg_node: Any, col_header: str, confirm_title: str) -> None:
                            tbl = find_first(dlg_node, role="table", max_depth=10)
                            self.assertIsNotNone(tbl, "Checkpoint table not found")

                            # Identify the saved CoW snapshot row (checkpoint ID > 0; row 0 is active checkpoint #0)
                            ti = tbl.queryTable()
                            target_row = -1
                            for r in range(int(ti.nRows)):
                                id_cell = ti.getAccessibleAt(r, 0)
                                id_txt = _safe_node_name(id_cell).strip() if id_cell is not None else ""
                                if id_txt.isdigit() and int(id_txt) > 0:
                                    target_row = r
                                    break
                            if target_row < 0:
                                target_row = max(0, int(ti.nRows) - 1)

                            # Prefer direct AT-SPI button widget on target_row (zero screen offsets)
                            action_thr: threading.Thread | None = None
                            col_btns = find_all(tbl, role="button", name=col_header, max_depth=6)
                            cell_btn = col_btns[target_row] if target_row < len(col_btns) else None
                            if cell_btn is not None and is_enabled(cell_btn):
                                action_thr = threading.Thread(
                                    target=lambda b=cell_btn: invoke_action(b, "Press"), daemon=True
                                )
                                action_thr.start()
                            else:
                                # Fallback: resolve the exact target_row cell via AT-SPI Table interface and use its own extents
                                col_idx = -1
                                for c in range(int(ti.nColumns)):
                                    if col_header.lower() in str(ti.getColumnDescription(c) or "").lower():
                                        col_idx = c
                                        break
                                if col_idx < 0:
                                    hdrs = find_all(tbl, role="table column header", max_depth=4)
                                    for idx, hdr in enumerate(hdrs):
                                        if _safe_node_name(hdr).strip().lower() == col_header.lower():
                                            col_idx = idx
                                            break
                                self.assertGreaterEqual(
                                    col_idx, 0, f"Checkpoint column '{col_header}' not found in table"
                                )
                                cell = ti.getAccessibleAt(target_row, col_idx)
                                self.assertIsNotNone(
                                    cell,
                                    f"Checkpoint table row {target_row} col {col_idx} ('{col_header}') cell missing",
                                )
                                cbb = cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                self.assertGreater(cbb.width, 0, f"Cell '{col_header}' has zero width")
                                self.assertGreater(cbb.height, 0, f"Cell '{col_header}' has zero height")
                                cx = int(cbb.x + cbb.width // 2)
                                cy = int(cbb.y + cbb.height // 2)
                                subprocess.run(["xdotool", "mousemove", str(cx), str(cy), "click", "1"], check=False)

                            confirm = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if confirm_title.lower() in _safe_node_name(d).lower()
                                    ),
                                    None,
                                ),
                                timeout=5.0,
                                interval=0.1,
                                description=f"'{confirm_title}' confirmation dialog",
                            )
                            yes_btn = find_first(confirm, role="button", name="Yes", max_depth=6)
                            self.assertIsNotNone(yes_btn, f"Yes button missing in '{confirm_title}'")
                            invoke_action(yes_btn, "Press")
                            wait_for(
                                lambda: all(
                                    confirm_title.lower() not in _safe_node_name(d).lower()
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                ),
                                timeout=5.0,
                                interval=0.1,
                                description=f"'{confirm_title}' dismissed",
                            )
                            if action_thr is not None:
                                action_thr.join(timeout=2.0)

                        # 3. Restore (roll back) the CoW checkpoint and verify cp_state reverts 999 -> 111
                        chk_dlg2, chk_h2 = _open_menu_dialog(
                            session.app,
                            session.frame,
                            session.pid,
                            "Debug",
                            "Process Checkpoints...",
                            title_contains="Checkpoint",
                            timeout=6.0,
                            retries=2,
                        )
                        try:
                            _click_cp_table_action(chk_dlg2, "Restore", "Restore Process Checkpoint")
                            time.sleep(0.5)
                            _dismiss_dialogs(session.app, session.frame)
                        finally:
                            _finish_helper(chk_h2)

                        val_reverted = wait_for(
                            lambda: (
                                v
                                if (v := parse_gdb_int_value(_send_gdb_cmd(session.frame, "print cp_state", wait_s=0.35))) == 111
                                else None
                            ),
                            timeout=6.0,
                            interval=0.25,
                            description="cp_state reverted to 111 after CoW checkpoint restore",
                        )
                        self.assertEqual(val_reverted, 111)

                        # 4. Delete the saved CoW checkpoint (id > 0) and confirm its row is removed from the table
                        chk_dlg3, chk_h3 = _open_menu_dialog(
                            session.app,
                            session.frame,
                            session.pid,
                            "Debug",
                            "Process Checkpoints...",
                            title_contains="Checkpoint",
                            timeout=6.0,
                            retries=2,
                        )
                        try:
                            tbl3 = find_first(chk_dlg3, role="table", max_depth=10)
                            self.assertIsNotNone(tbl3, "Checkpoint table not found before Delete")

                            def _cp_id_list(t_node: Any) -> list[str]:
                                ti_cur = t_node.queryTable()
                                ids: list[str] = []
                                for rr in range(int(ti_cur.nRows)):
                                    c0 = ti_cur.getAccessibleAt(rr, 0)
                                    ids.append(_safe_node_name(c0).strip() if c0 is not None else "")
                                return ids

                            ids_before_del = _cp_id_list(tbl3)
                            deleted_ids = [cid for cid in ids_before_del if cid.isdigit() and int(cid) > 0]
                            self.assertTrue(
                                deleted_ids,
                                f"Expected a saved checkpoint (id > 0) before Delete, saw IDs={ids_before_del!r}",
                            )
                            target_del_id = deleted_ids[0]
                            _click_cp_table_action(chk_dlg3, "Delete", "Delete Process Checkpoint")
                            wait_for(
                                lambda: (
                                    (t_now := find_first(chk_dlg3, role="table", max_depth=10)) is not None
                                    and target_del_id not in (cur_ids := _cp_id_list(t_now))
                                    and len(cur_ids) < len(ids_before_del)
                                ),
                                timeout=5.0,
                                interval=0.15,
                                description=f"CoW checkpoint #{target_del_id} row removed after Delete",
                            )
                            _dismiss_dialogs(session.app, session.frame)
                        finally:
                            _finish_helper(chk_h3)
                    finally:
                        _stop_session_if_active(session.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")


if __name__ == "__main__":
    unittest.main()
