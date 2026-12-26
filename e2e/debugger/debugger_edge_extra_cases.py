"""Additional live test case mixin for
e2e/debugger/test_gui_debugger_edge_cases.py.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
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
    _assert_frame_responsive,
)
from e2e.debugger.debugger_edge_helpers import (  # noqa: E402
    _find_gdb_console_controls,
    _find_line_bp_dialog_atspi,
    _find_line_bp_x11_windows,
    _gdb_info_breakpoints_latest,
    _is_showing,
    _read_breakpoints_dock_cells,
    _read_live_pc_hex,
    _read_text_tail,
    _send_gdb_cmd,
    _wait_for_stopped,
    count_breakpoints_dock_rows_for_location,
    count_gdb_breakpoints_for_location,
    find_child_debugger_pids,
    format_debugger_edge_report,
    generate_bulk_breakpoints_list,
    is_reverse_recording_unsupported_error,
    verify_ip_changed,
)
from e2e.debugger.debugger_edge_ui_helpers import (  # noqa: E402
    _right_click_editor_gutter_at_line,
    _x11_send_keysym,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
    verify_registers_populated,
)
from e2e.pyatspi_smoke import _safe_node_name  # noqa: E402


class DebuggerEdgeExtraCasesMixin:
    """Additional live test cases mixed into DebuggerEdgeCasesLiveTests."""

    def test_03_reverse_stepping_record_history(self) -> None:
        """Enable Record Execution History, step forward, verify Back and Reverse
        Continue (Rev) IP revert.
        """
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

                    # Step forward two lines so Back reverts ip2 -> ip1 and Rev
                    # runs back to main (ip0)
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

                    # 2. Reverse Continue (Rev) back to earlier main breakpoint
                    # (ip0)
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
        """Load 250 breakpoints via batch GDB script, verify responsiveness, then
        delete all cleanly.
        """
        with tempfile.TemporaryDirectory(prefix="gl_dbg_edge_04_") as td:
            ws = Path(td) / "ws"
            cfg = Path(td) / "cfg"
            ws.mkdir(parents=True, exist_ok=True)
            cfg.mkdir(parents=True, exist_ok=True)
            iso_bin = ws / "c17_demo"
            shutil.copy2((REPO_ROOT / "build" / "bin" / "c17_demo").resolve(), iso_bin)

            bulk_list = generate_bulk_breakpoints_list(count=250, prefix="c17_bulk_")
            self.assertEqual(len(bulk_list), 250)
            # Write a GDB batch script installing 250 pending breakpoints
            # safely (set breakpoint pending on)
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

                    # Source 250 breakpoints and confirm GDB reports the 250th
                    # bulk breakpoint while GridLock stays responsive
                    _send_gdb_cmd(session.frame, f"source {gdb_batch}", wait_s=1.2)
                    info_out = _send_gdb_cmd(session.frame, "info breakpoints 251", wait_s=0.5)
                    self.assertIn("c17_bulk_250", info_out, f"Expected 250th bulk breakpoint installed in GDB: {info_out[-400:]!r}")
                    _assert_frame_responsive(session.frame)

                    # Clear all breakpoints cleanly and confirm zero
                    # breakpoints remain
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
        """SIGKILL child gdb mid-session, assert GridLock stays alive/responsive,
        then start a clean new session.
        """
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

                    # Find ONLY child gdb PID(s) spawned by this
                    # GridLockSession and SIGKILL them
                    gdb_pids = wait_for(
                        lambda: pids if (pids := find_child_debugger_pids(session.pid, direct_only=False)) else None,
                        timeout=5.0,
                        description="child gdb PID under GridLockSession",
                    )
                    for gpid in gdb_pids:
                        os.kill(gpid, signal.SIGKILL)

                    # Verify killed gdb PIDs exit and GridLock stays alive &
                    # responsive (zero segfault/hang)
                    wait_for(
                        lambda: not any(p in find_child_debugger_pids(session.pid, direct_only=False) for p in gdb_pids),
                        timeout=5.0,
                        description="SIGKILLed gdb PIDs reaped",
                    )
                    time.sleep(0.5)
                    self.assertIsNone(session.proc.poll(), "GridLock must NOT crash when child gdb dies via SIGKILL")
                    _assert_frame_responsive(session.frame)

                    # Ensure session resets cleanly and start a brand-new debug
                    # session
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
        """Verify Prompt 645: ConditionalBreakpointDialog AT-SPI2 exposure, F9
        remove from condition edit, and zero duplicate BPs.
        """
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

                        # 1. Open ConditionalBreakpointDialog on fresh line
                        # main.c:62 (no pre-existing BP)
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

                        # 2. Set condition on fresh line -> Done -> assert
                        # exact 1 dock row & 1 GDB BP (no duplicate)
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

                        # 3. Reopen Edit Breakpoint / Condition... -> focus
                        # m_conditionEdit -> press F9 -> removes & closes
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
                                # Best-effort AT-SPI2/UI probe; continue on
                                # transient error.
                                pass
                            time.sleep(0.1)
                            # Also click inside cond_edit2 via its AT-SPI
                            # extents to ensure X11 focus on m_conditionEdit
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
                            # Send pure unmodified XK_F9 (0xFFC6, state=0) via
                            # XSendEvent so xdotool does not
                            # synthesize Control_L+F9 (which collides with KDE
                            # Plasma Expose = Ctrl+F9).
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
