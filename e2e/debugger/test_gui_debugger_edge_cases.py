"""Live pyatspi GUI tests for debugger edge cases: conditional/hit/log
breakpoints, hardware watchpoints, DifferentialGrid, stepping depth, reverse
stepping, bulk breakpoints, and GDB crash recovery.
"""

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
    is_checked,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.config.test_gui_config_autoreload import (  # noqa: E402
    atomic_write_text,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
)
from e2e.debugger.debugger_edge_extra_cases import (  # noqa: E402
    DebuggerEdgeExtraCasesMixin,
)
from e2e.debugger.debugger_edge_helpers import (  # noqa: E402, F401
    _editor_gutter_node_bounds,
    _find_debug_menu_item,
    _find_gdb_console_controls,
    _find_line_bp_dialog_atspi,
    _find_line_bp_x11_windows,
    _find_toolbar_step_into,
    _gdb_info_breakpoints_latest,
    _has_line_bp_in_dock,
    _invoke_async_safe,
    _is_logpoint_in_dock,
    _is_showing,
    _live_prereqs,
    _parse_proc_stat,
    _read_breakpoints_dock_cells,
    _read_live_pc_hex,
    _read_program_output_text,
    _read_text_tail,
    _read_variables_focused_rank_text,
    _select_bottom_tab,
    _send_gdb_cmd,
    _wait_for_rank1_paused_in_mpi_diag,
    _wait_for_stopped,
    _x11_windows_for_pid,
    count_breakpoints_dock_rows_for_location,
    count_gdb_breakpoints_for_location,
    DEBUGGER_COMM_NAMES,
    find_child_debugger_pids,
    format_debugger_edge_report,
    generate_bulk_breakpoints_list,
    gutter_remove_menu_step,
    is_reverse_recording_unsupported_error,
    REVERSE_UNSUPPORTED_ERROR_PHRASES,
    verify_ip_changed,
)
from e2e.debugger.debugger_edge_ui_helpers import (  # noqa: E402, F401
    _add_rbreak_via_dialog,
    _configure_line_bp_via_dialog,
    _create_watchpoint_via_ecc_dialog,
    _insert_temporary_bp_via_gutter_menu,
    _remove_line_bp_via_gutter,
    _right_click_editor_gutter_at_line,
    _toggle_next_address_bp_via_disasm_ui,
    _trigger_force_early_return_via_dialog,
    _trigger_jump_via_dialog,
    _x11_send_keysym,
    compute_disasm_row_click_y,
    open_x11_popup_menu_with_retry,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
    HEX_ADDR_RE,
    parse_disasm_address_header,
    verify_call_stack_has_frame,
    verify_registers_populated,
)
from e2e.editor.test_gui_explorer_and_editor_safety import (  # noqa: E402
    _find_x11_window_id,
    _go_to_line,
    _window_relative_coords,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)
from e2e.vcs.test_gui_git_vcs import _read_text_node  # noqa: E402


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class DebuggerEdgeCasesLiveTests(DebuggerEdgeExtraCasesMixin, unittest.TestCase):
    """Live pyatspi GUI E2E suite for Prompt 49 debugger edge cases."""

    gridlock_bin: str = ""

    @classmethod
    def setUpClass(cls) -> None:
        cls.gridlock_bin = str(resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT))

    def test_01_conditional_bp_hit_logpoint_watchpoint_and_stepping_depth(self) -> None:
        """Drive conditional/hit/logpoint/tbreak/rbreak/*0x... BPs, watchpoint,
        and stepping variants via GridLock UI.
        """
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

                        # Wait for c/c17/main.c tab to open in editor after
                        # hitting main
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

                        # 1. Logpoint at main.c:63 ('LP_STEP={step}') +
                        # Conditional BP at main.c:64 ('step == 3') via UI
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

                        # 2. Stepping variants via UI: Step Into -> Force Early
                        # Return... -> Step Over -> stepi -> nexti -> Run to
                        # Cursor -> Jump...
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

                        # Remove logpoint (line 63) and conditional BP (line
                        # 64) via gutter context menu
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

                        # Set Next Statement / Jump... -> set tbreak on line 63
                        # so GDB stops right at jump target (0x4007d1)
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

                        # 3. Hit-count (Ignore) BP via
                        # ConditionalBreakpointDialog at main.c:61 (Ignore: 2
                        # hits)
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

                        # 4. Temporary BP (tbreak) via gutter context menu at
                        # main.c:62 -> auto-deletes after 1 hit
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

                        # 5. Regex BP (rbreak) via Debug -> Break on Function
                        # Regex (rbreak)... + Step Out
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

                        # 6. Address BP (*0x...) via DisassemblyView context
                        # menu Toggle Breakpoint (0x...)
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

                        # 7. Hardware write watchpoint on watched_counter via
                        # Execution Control Center dialog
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
        """Verify 2-rank MPI DifferentialGrid divergence and
        auto_focus_stopped_rank true vs false behavior.
        """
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

                    # Add 'rank' watch expression in DifferentialGrid (Watch
                    # dock)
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

                    # Advance both ranks past MPI_Comm_rank (line 35) to
                    # MPI_Barrier (line 70)
                    _send_gdb_cmd(session.frame, "break mpi_halo.c:70", wait_s=0.4)
                    invoke_action(cont_btn if cont_btn and is_enabled(cont_btn) else run_btn, "Press")
                    time.sleep(0.8)
                    _wait_for_stopped(session.frame, timeout=15.0)

                    # Verify DifferentialGrid (Watch expressions) displays
                    # divergent values '0' and '1'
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

            # Part B: Verify auto_focus_stopped_rank = true switches focus to
            # Rank 1, while false keeps Rank 0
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

                        # Wait until both ranks settle at main and Continue is
                        # enabled
                        wait_for(
                            lambda: cont_btn is not None and is_enabled(cont_btn),
                            timeout=6.0,
                            interval=0.1,
                            description="Continue enabled with both ranks stopped at main",
                        )
                        time.sleep(0.8)

                        # Continue all ranks: Rank 0 blocks in MPI_Barrier
                        # (Running), Rank 1 hits rank1_only_stop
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


if __name__ == "__main__":
    unittest.main()
