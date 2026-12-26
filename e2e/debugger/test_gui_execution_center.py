"""Live pyatspi deep walkthrough of GridLock's Execution Control Center (idle
sections/tabs + paused 2-rank MPI).
"""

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
from typing import Any, Sequence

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
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _finish_helper,
    _open_menu_dialog,
    _snapshot_child_pids,
    detect_child_orphans,
    find_visible_dialog,
)
from e2e.debugger.execution_center_extra_cases import (  # noqa: E402
    ExecutionCenterExtraCasesMixin,
)
from e2e.debugger.execution_center_helpers import (  # noqa: E402, F401
    _clean_section_label,
    _click_ecc_table_cell,
    _close_ecc_dialog,
    _exercise_showing_controls,
    _find_ecc_sidebar_button,
    _find_ecc_x11_window_id,
    _find_signal_row_cells,
    _gdb_console_cmd_delta,
    _live_prereqs,
    _open_create_event_point_from_ecc,
    _read_text_safe,
    _safe_role,
    _select_combo_item_by_text,
    audit_ecc_dialog_controls,
    classify_ecc_control,
    ECC_DESTRUCTIVE_OR_MODAL_PATTERNS,
    ECC_INTERACTIVE_ROLES,
    format_ecc_coverage_report,
    parse_gdb_breakpoint_enabled,
    parse_gdb_signal_disposition,
    parse_per_rank_pc,
    parse_timepoint_elapsed_metrics,
)
from e2e.debugger.test_gui_debugger_edge_cases import (  # noqa: E402
    _find_gdb_console_controls,
    _read_text_tail,
    _send_gdb_cmd,
    find_child_debugger_pids,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
    verify_call_stack_has_frame,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiExecutionCenterLive(ExecutionCenterExtraCasesMixin, unittest.TestCase):
    """Live AT-SPI2 functional walkthrough of GridLock's Execution Control Center."""

    def test_execution_control_center_full_walkthrough_and_paused_mpi(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        before_pids = _snapshot_child_pids()
        rows: list[dict[str, Any]] = []
        all_skips: dict[str, str] = {}
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        self.addCleanup(
            lambda: os.environ.pop("QT_QPA_PLATFORM", None)
            if saved_qpa is None
            else os.environ.__setitem__("QT_QPA_PLATFORM", saved_qpa)
        )

        with tempfile.TemporaryDirectory(prefix="gridlock-ecc-e2e-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            tgt = ws_dir / "hpc_c_mpi_halo"
            shutil.copy2(REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo", tgt)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                target=tgt,
                extra_args=["--ranks", "2", "--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                try:
                    # Phase 1: Open Execution Control Center and exercise every
                    # tab and sidebar section
                    ecc_dlg, helper = _open_menu_dialog(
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
                        audit = audit_ecc_dialog_controls(ecc_dlg)
                        self.assertGreaterEqual(
                            audit["total"],
                            20,
                            f"Expected >= 20 controls in Execution Control Center, found {audit['total']}",
                        )
                        for sk in audit["skipped"]:
                            all_skips[f"{sk['role']}:{sk['name'] or '(unnamed)'}"] = sk["skip_reason"]

                        # Exercise every page tab in the detail inspector
                        tab_nodes = find_all(ecc_dlg, role="page tab", max_depth=8)
                        tabs_exercised = 0
                        for tab in tab_nodes:
                            tname = _safe_node_name(tab).strip()
                            if not tname:
                                continue
                            if "showing" in get_state_names(tab):
                                invoke_action(tab, "Press")
                                time.sleep(0.06)
                                tabs_exercised += 1
                        rows.append(
                            {
                                "section": f"Inspector Tabs ({len(tab_nodes)})",
                                "controls_found": len(tab_nodes),
                                "exercised": tabs_exercised,
                                "skipped": len(tab_nodes) - tabs_exercised,
                                "status": "PASS",
                            }
                        )

                        # Exercise every safe sidebar section button
                        sidebar_buttons = [
                            entry["node"]
                            for entry in audit["safe"]
                            if entry["role"] == "button" and "showing" in get_state_names(entry["node"])
                        ]
                        self.assertGreaterEqual(
                            len(sidebar_buttons),
                            8,
                            f"Expected >= 8 sidebar sections in ECC, found {len(sidebar_buttons)}",
                        )
                        for btn in sidebar_buttons:
                            raw_label = _safe_node_name(btn).strip()
                            label = _clean_section_label(raw_label)
                            invoke_action(btn, "Press")
                            time.sleep(0.08)
                            found_ct, ex_ct, sk_list = _exercise_showing_controls(ecc_dlg)
                            for sk_key, sk_reason in sk_list:
                                all_skips[sk_key] = sk_reason
                            rows.append(
                                {
                                    "section": label,
                                    "controls_found": found_ct,
                                    "exercised": ex_ct + 1,  # +1 for section navigation press
                                    "skipped": len(sk_list),
                                    "status": "PASS",
                                }
                            )

                        # Exercise Caliper Profiler ECC preset selection (Off
                        # -> runtime-report -> openmp-report -> Off)
                        cal_btn = _find_ecc_sidebar_button(ecc_dlg, "Caliper Profiler")
                        invoke_action(cal_btn, "Press")
                        time.sleep(0.15)
                        preset_combo = wait_for(
                            lambda: next(
                                (
                                    c
                                    for c in find_all(ecc_dlg, role="combo box", max_depth=10)
                                    if "showing" in get_state_names(c) and is_enabled(c)
                                ),
                                None,
                            ),
                            timeout=4.0,
                            interval=0.08,
                            description="Caliper Profiler Preset combo box",
                        )

                        def _caliper_page_text() -> str:
                            parts: list[str] = []
                            for n in find_all(ecc_dlg, max_depth=12):
                                if "showing" not in get_state_names(n):
                                    continue
                                r = _safe_role(n)
                                if r == "label":
                                    nm = _safe_node_name(n).strip()
                                    if nm:
                                        parts.append(nm)
                                elif r == "text":
                                    txt = _read_text_safe(n).strip()
                                    if txt:
                                        parts.append(txt)
                            return "\n".join(parts)

                        _select_combo_item_by_text(preset_combo, "runtime-report")
                        cal_rt_txt = wait_for(
                            lambda: (
                                txt
                                if "CALI_CONFIG=runtime-report" in (txt := _caliper_page_text())
                                else None
                            ),
                            timeout=3.0,
                            interval=0.08,
                            description="Caliper env summary showing CALI_CONFIG=runtime-report",
                        )
                        self.assertIn("CALI_CONFIG=runtime-report", cal_rt_txt)
                        self.assertIn("on", _safe_node_name(cal_btn).lower() + "\n" + cal_rt_txt.lower())

                        _select_combo_item_by_text(preset_combo, "openmp-report")
                        cal_omp_txt = wait_for(
                            lambda: (
                                txt
                                if "CALI_CONFIG=openmp-report" in (txt := _caliper_page_text())
                                else None
                            ),
                            timeout=3.0,
                            interval=0.08,
                            description="Caliper env summary showing CALI_CONFIG=openmp-report",
                        )
                        self.assertIn("CALI_CONFIG=openmp-report", cal_omp_txt)
                        self.assertIn("CALI_USE_OMPT=1", cal_omp_txt)

                        _select_combo_item_by_text(preset_combo, "Off")
                        cal_off_txt = wait_for(
                            lambda: (
                                txt
                                if "(disabled)" in (txt := _caliper_page_text()).lower()
                                or "profiling disabled" in txt.lower()
                                else None
                            ),
                            timeout=3.0,
                            interval=0.08,
                            description="Caliper Profiler restored to Off",
                        )
                        self.assertNotIn("CALI_CONFIG=", cal_off_txt)
                        rows.append(
                            {
                                "section": "Caliper Profiler Presets",
                                "controls_found": 3,
                                "exercised": 3,
                                "skipped": 0,
                                "status": "PASS",
                            }
                        )

                        _close_ecc_dialog(session.app, session.frame, ecc_dlg)
                    finally:
                        _finish_helper(helper)

                    _assert_frame_responsive(session.frame)

                    # Phase 2: Pause at main on 2-rank MPI session and verify
                    # live state inside ECC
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
                        timeout=20.0,
                        interval=0.25,
                        description="2-rank MPI execution paused at main",
                    )

                    paused_dlg, paused_helper = _open_menu_dialog(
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
                        paused_audit = audit_ecc_dialog_controls(paused_dlg)
                        # Verify Breakpoints section reflects the live 'main'
                        # breakpoint
                        bp_sec = next(
                            (
                                e["node"]
                                for e in paused_audit["safe"]
                                if e["role"] == "button" and "breakpoints" in e["name"].lower()
                            ),
                            None,
                        )
                        if bp_sec is not None:
                            invoke_action(bp_sec, "Press")
                            time.sleep(0.1)

                        cells = [
                            _safe_node_name(c).strip()
                            for c in find_all(paused_dlg, role="table cell", max_depth=10)
                            if _safe_node_name(c).strip()
                        ]
                        self.assertTrue(
                            any("main" in c for c in cells),
                            f"Expected paused ECC Breakpoints table to reflect 'main' (cells sample: {cells[:12]})",
                        )

                        # Verify Execution Scope section exposes live rank
                        # lockstep / thread controls
                        scope_sec = next(
                            (
                                e["node"]
                                for e in paused_audit["safe"]
                                if e["role"] == "button" and "execution scope" in e["name"].lower()
                            ),
                            None,
                        )
                        self.assertIsNotNone(scope_sec, "Execution Scope section button missing")
                        invoke_action(scope_sec, "Press")
                        time.sleep(0.1)
                        scope_combos = [
                            c
                            for c in find_all(paused_dlg, role="combo box", max_depth=10)
                            if "showing" in get_state_names(c) and is_enabled(c)
                        ]
                        self.assertGreater(
                            len(scope_combos),
                            0,
                            "Expected enabled Execution Scope combo box controls during paused MPI session",
                        )
                        # Verify mutating a real ECC setting (toggling
                        # breakpoint 'Enabled' checkbox)
                        # propagates directly to the main debugger Breakpoints
                        # dock ('[fn] main' checked -> unchecked -> checked)!
                        if bp_sec is not None:
                            invoke_action(bp_sec, "Press")
                            time.sleep(0.15)

                        def _find_main_bp_tree_item() -> Any | None:
                            bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                            if bp_panel is None:
                                return None
                            bp_tree = find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
                            if bp_tree is None:
                                return None
                            for cell in find_all(bp_tree, role="table cell", max_depth=4):
                                if "main" in _safe_node_name(cell):
                                    return cell
                            return None

                        main_bp_cell = wait_for(
                            _find_main_bp_tree_item,
                            timeout=4.0,
                            interval=0.1,
                            description="Breakpoints dock '[fn] main' tree item",
                        )
                        self.assertTrue(
                            is_checked(main_bp_cell),
                            "Expected '[fn] main' breakpoint initially checked in main Breakpoints dock",
                        )

                        enabled_cb = wait_for(
                            lambda: next(
                                (
                                    cb
                                    for cb in find_all(paused_dlg, role="check box", name="Enabled", max_depth=10)
                                    if "showing" in get_state_names(cb) and is_enabled(cb)
                                ),
                                None,
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="ECC Breakpoint detail 'Enabled' checkbox",
                        )
                        self.assertTrue(is_checked(enabled_cb), "Expected ECC 'Enabled' checkbox initially checked")

                        # Verify initial live GDB Console breakpoint enabled
                        # state via parse_gdb_breakpoint_enabled
                        bp_gdb_init = _gdb_console_cmd_delta(session.frame, "info breakpoints", wait_s=0.5)
                        self.assertIs(
                            parse_gdb_breakpoint_enabled(bp_gdb_init, "main"),
                            True,
                            f"Expected live GDB 'main' breakpoint initially enabled (y), got:\n{bp_gdb_init}",
                        )

                        # Disable breakpoint via ECC and confirm BOTH
                        # Breakpoints dock AND live GDB Console reflect 'n'
                        invoke_action(enabled_cb, "Press")
                        wait_for(
                            lambda: not is_checked(enabled_cb),
                            timeout=3.0,
                            interval=0.05,
                            description="ECC 'Enabled' checkbox unchecked",
                        )
                        wait_for(
                            lambda: (c := _find_main_bp_tree_item()) is not None and not is_checked(c),
                            timeout=4.0,
                            interval=0.1,
                            description="Main Breakpoints dock '[fn] main' unchecked after ECC disable",
                        )
                        bp_gdb_disabled = wait_for(
                            lambda: (
                                out
                                if parse_gdb_breakpoint_enabled(
                                    (out := _gdb_console_cmd_delta(session.frame, "info breakpoints", wait_s=0.45)),
                                    "main",
                                )
                                is False
                                else None
                            ),
                            timeout=4.5,
                            interval=0.25,
                            description="Live GDB Console 'info breakpoints' reflecting main disabled (n)",
                        )
                        self.assertIs(parse_gdb_breakpoint_enabled(bp_gdb_disabled, "main"), False)

                        # Re-enable breakpoint via ECC and confirm BOTH
                        # Breakpoints dock AND live GDB Console reflect 'y'
                        invoke_action(enabled_cb, "Press")
                        wait_for(
                            lambda: is_checked(enabled_cb),
                            timeout=3.0,
                            interval=0.05,
                            description="ECC 'Enabled' checkbox re-checked",
                        )
                        wait_for(
                            lambda: (c := _find_main_bp_tree_item()) is not None and is_checked(c),
                            timeout=4.0,
                            interval=0.1,
                            description="Main Breakpoints dock '[fn] main' re-checked after ECC enable",
                        )
                        bp_gdb_reenabled = wait_for(
                            lambda: (
                                out
                                if parse_gdb_breakpoint_enabled(
                                    (out := _gdb_console_cmd_delta(session.frame, "info breakpoints", wait_s=0.45)),
                                    "main",
                                )
                                is True
                                else None
                            ),
                            timeout=4.5,
                            interval=0.25,
                            description="Live GDB Console 'info breakpoints' reflecting main re-enabled (y)",
                        )
                        self.assertIs(parse_gdb_breakpoint_enabled(bp_gdb_reenabled, "main"), True)

                        # Mutate ECC Signal Disposition for SIGUSR1 and assert
                        # live GDB Console sync via
                        # parse_gdb_signal_disposition
                        sig_sec = _find_ecc_sidebar_button(paused_dlg, "Signal Disposition")
                        invoke_action(sig_sec, "Press")
                        time.sleep(0.2)
                        stop_cell, _print_cell, pass_cell = _find_signal_row_cells(paused_dlg, "SIGUSR1")

                        def _wait_gdb_sig_state(
                            expected: dict[str, bool],
                            desc: str,
                        ) -> dict[str, bool]:
                            out = wait_for(
                                lambda: (
                                    raw
                                    if parse_gdb_signal_disposition(
                                        (raw := _gdb_console_cmd_delta(session.frame, "info signals SIGUSR1", wait_s=0.45)),
                                        "SIGUSR1",
                                    )
                                    == expected
                                    else None
                                ),
                                timeout=5.0,
                                interval=0.25,
                                description=desc,
                            )
                            parsed = parse_gdb_signal_disposition(out, "SIGUSR1")
                            assert parsed is not None
                            return parsed

                        # ECC SIGUSR1 starts as Stop=False, Print=True,
                        # Pass=True; toggle Stop -> True, Pass -> False, then
                        # restore
                        _click_ecc_table_cell(session.pid, stop_cell)
                        self.assertEqual(
                            _wait_gdb_sig_state(
                                {"stop": True, "print": True, "pass": True},
                                "Live GDB Console 'info signals SIGUSR1' synced to Stop=Yes, Print=Yes, Pass=Yes",
                            ),
                            {"stop": True, "print": True, "pass": True},
                        )

                        _click_ecc_table_cell(session.pid, pass_cell)
                        self.assertEqual(
                            _wait_gdb_sig_state(
                                {"stop": True, "print": True, "pass": False},
                                "Live GDB Console 'info signals SIGUSR1' synced to Stop=Yes, Print=Yes, Pass=No",
                            ),
                            {"stop": True, "print": True, "pass": False},
                        )

                        _click_ecc_table_cell(session.pid, stop_cell)
                        self.assertEqual(
                            _wait_gdb_sig_state(
                                {"stop": False, "print": True, "pass": False},
                                "Live GDB Console 'info signals SIGUSR1' synced to Stop=No, Print=Yes, Pass=No",
                            ),
                            {"stop": False, "print": True, "pass": False},
                        )

                        _click_ecc_table_cell(session.pid, pass_cell)
                        self.assertEqual(
                            _wait_gdb_sig_state(
                                {"stop": False, "print": True, "pass": True},
                                "Live GDB Console 'info signals SIGUSR1' restored to Stop=No, Print=Yes, Pass=Yes",
                            ),
                            {"stop": False, "print": True, "pass": True},
                        )

                        rows.append(
                            {
                                "section": "Live GDB Sync (BP + Signals)",
                                "controls_found": paused_audit["total"],
                                "exercised": 8 + len(scope_combos),
                                "skipped": len(paused_audit["skipped"]),
                                "status": "PASS",
                            }
                        )
                        _close_ecc_dialog(session.app, session.frame, paused_dlg)
                    finally:
                        _finish_helper(paused_helper)
                finally:
                    _stop_session_if_active(session.frame)

        print(
            f"\n[ecc] Execution Control Center Coverage Summary:\n{format_ecc_coverage_report(rows)}\n"
            f"[ecc] Skipped destructive/modal controls ({len(all_skips)}):",
            flush=True,
        )
        for k in sorted(all_skips):
            print(f"  - {k}: {all_skips[k]}", flush=True)

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")


if __name__ == "__main__":
    unittest.main()
