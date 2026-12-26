"""Additional live test case mixin for e2e/debugger/test_gui_execution_center.py."""

from __future__ import annotations

import os
import re
import shutil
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
    get_state_names,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _finish_helper,
    _open_menu_dialog,
    _snapshot_child_pids,
    detect_child_orphans,
    find_visible_dialog,
)
from e2e.debugger.execution_center_helpers import (  # noqa: E402
    _close_ecc_dialog,
    _find_ecc_sidebar_button,
    _find_ecc_x11_window_id,
    _gdb_console_cmd_delta,
    _open_create_event_point_from_ecc,
    _select_combo_item_by_text,
    format_ecc_coverage_report,
    parse_per_rank_pc,
    parse_timepoint_elapsed_metrics,
)
from e2e.debugger.test_gui_debugger_edge_cases import (  # noqa: E402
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


class ExecutionCenterExtraCasesMixin:
    """Additional live test cases mixed into TestGuiExecutionCenterLive."""

    def test_02_focused_rank_scope_paired_timepoint_hit_history_and_snapshots(self) -> None:
        """Verify Focused Rank stepping isolation, paired Timepoint metrics, and
        Hit History/Snapshots population.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool is required to click '+ New Event Point' inside Execution Control Center")
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        mpi_src = (REPO_ROOT / "hpc" / "c" / "mpi_halo.c").resolve()
        self.assertTrue(mpi_src.is_file(), f"Missing MPI source fixture: {mpi_src}")

        before_pids = _snapshot_child_pids()
        rows: list[dict[str, Any]] = []
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-ecc-deep-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)
                (cfg_dir / "config.toml").write_text(
                    "schema_version = 1\n\n[debugger]\nauto_focus_stopped_rank = false\n",
                    encoding="utf-8",
                )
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
                        _add_function_breakpoint(session.frame, "main")
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb, "Main Toolbar not found")
                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2)
                        step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(cont_btn)
                        self.assertIsNotNone(step_over)

                        invoke_action(run_btn, "Press")
                        wait_for(
                            lambda: is_enabled(step_over) and verify_call_stack_has_frame(session.frame, "main"),
                            timeout=20.0,
                            interval=0.25,
                            description="2-rank MPI paused at main",
                        )

                        # Advance both ranks past MPI_Init/MPI_Comm_rank to
                        # pure local code at mpi_halo.c:49 (dom.rank = rank;)
                        _gdb_console_cmd_delta(session.frame, f"break {mpi_src}:49", wait_s=0.45)
                        wait_for(
                            lambda: is_enabled(cont_btn),
                            timeout=5.0,
                            interval=0.1,
                            description="Continue enabled before advancing to mpi_halo.c:49",
                        )
                        time.sleep(0.5)
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.7)
                        wait_for(
                            lambda: is_enabled(step_over),
                            timeout=15.0,
                            interval=0.2,
                            description="2-rank MPI paused at mpi_halo.c:49",
                        )

                        # Query per-rank $pc before switching to Focused Rank
                        # scope
                        def _query_both_rank_pcs() -> dict[int, str] | None:
                            out = _gdb_console_cmd_delta(session.frame, "p/x $pc", wait_s=0.5)
                            pcs = parse_per_rank_pc(out)
                            if 0 in pcs and 1 in pcs:
                                return pcs
                            return None

                        pcs_before = wait_for(
                            _query_both_rank_pcs,
                            timeout=6.0,
                            interval=0.25,
                            description="per-rank $pc for Rank 0 and Rank 1 before Focused Rank step",
                        )

                        # 1. Switch Execution Scope -> Focused rank only, step
                        # Rank 0, assert ONLY Rank 0 PC changes
                        ecc_dlg, ecc_h = _open_menu_dialog(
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
                            scope_btn = _find_ecc_sidebar_button(ecc_dlg, "Execution Scope")
                            invoke_action(scope_btn, "Press")
                            time.sleep(0.15)
                            scope_combo = wait_for(
                                lambda: next(
                                    (
                                        c
                                        for c in find_all(ecc_dlg, role="combo box", max_depth=10)
                                        if "showing" in get_state_names(c)
                                        and is_enabled(c)
                                        and any(
                                            "focused rank" in _safe_node_name(it).lower()
                                            for it in find_all(c, role="list item", max_depth=4)
                                        )
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.08,
                                description="Execution Scope 'Default MPI stepping scope' combo",
                            )
                            _select_combo_item_by_text(scope_combo, "Focused rank only")
                            time.sleep(0.2)
                            _close_ecc_dialog(session.app, session.frame, ecc_dlg)
                        finally:
                            _finish_helper(ecc_h)

                        # Step Over twice on Rank 0 in Focused Rank mode
                        for _ in range(2):
                            invoke_action(step_over, "Press")
                            time.sleep(0.45)
                            wait_for(
                                lambda: is_enabled(step_over),
                                timeout=10.0,
                                interval=0.15,
                                description="Step Over completed on Focused Rank 0",
                            )

                        pcs_after = wait_for(
                            _query_both_rank_pcs,
                            timeout=6.0,
                            interval=0.25,
                            description="per-rank $pc for Rank 0 and Rank 1 after Focused Rank step",
                        )
                        self.assertNotEqual(
                            int(pcs_after[0], 16),
                            int(pcs_before[0], 16),
                            f"Expected Rank 0 PC to advance under Focused Rank scope ({pcs_before} -> {pcs_after})",
                        )
                        self.assertEqual(
                            int(pcs_after[1], 16),
                            int(pcs_before[1], 16),
                            f"Expected Rank 1 PC to remain unchanged under Focused Rank scope ({pcs_before} -> {pcs_after})",
                        )
                        rows.append(
                            {
                                "section": "Focused Rank Scope",
                                "controls_found": 2,
                                "exercised": 2,
                                "skipped": 0,
                                "status": "PASS",
                            }
                        )

                        # 2. Restore All MPI ranks (lockstep), create paired
                        # Timepoint (56 -> 70) + stopping BP (110) via ECC
                        ecc_dlg2, ecc_h2 = _open_menu_dialog(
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
                            scope_btn = _find_ecc_sidebar_button(ecc_dlg2, "Execution Scope")
                            invoke_action(scope_btn, "Press")
                            time.sleep(0.15)
                            scope_combo = wait_for(
                                lambda: next(
                                    (
                                        c
                                        for c in find_all(ecc_dlg2, role="combo box", max_depth=10)
                                        if "showing" in get_state_names(c)
                                        and is_enabled(c)
                                        and any(
                                            "lockstep" in _safe_node_name(it).lower()
                                            for it in find_all(c, role="list item", max_depth=4)
                                        )
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.08,
                                description="Execution Scope combo to restore All MPI ranks (lockstep)",
                            )
                            _select_combo_item_by_text(scope_combo, "All MPI ranks")
                            time.sleep(0.15)

                            # Create Paired Timepoint (mpi_halo.c:56 ->
                            # mpi_halo.c:70) via ECC Timepoints -> + New Event
                            # Point
                            tp_btn = _find_ecc_sidebar_button(ecc_dlg2, "Timepoints")
                            invoke_action(tp_btn, "Press")
                            time.sleep(0.15)
                            ep_dlg = _open_create_event_point_from_ecc(session, ecc_dlg2)
                            type_combo = find_first(ep_dlg, role="combo box", max_depth=10)
                            if type_combo is not None and "timepoint" not in _safe_node_name(type_combo).lower():
                                _select_combo_item_by_text(type_combo, "Timepoint")
                                time.sleep(0.15)
                            tp_edits = [
                                e
                                for e in find_all(ep_dlg, role="text", max_depth=12)
                                if "showing" in get_state_names(e) and is_enabled(e)
                            ]
                            self.assertGreaterEqual(
                                len(tp_edits),
                                2,
                                f"Expected Start and End text inputs in Timepoint dialog, found {len(tp_edits)}",
                            )
                            set_text(tp_edits[0], f"{mpi_src}:56")
                            set_text(tp_edits[1], f"{mpi_src}:70")
                            create_btn = find_first(ep_dlg, role="button", name="Create Event Point", max_depth=10)
                            self.assertIsNotNone(create_btn, "Create Event Point button missing")
                            invoke_action(create_btn, "Press")
                            wait_for(
                                lambda: find_visible_dialog(session.app, session.frame, title_contains="Create Event Point")
                                is None,
                                timeout=4.0,
                                interval=0.08,
                                description="Timepoint Create Event Point dialog closed",
                            )
                            time.sleep(0.25)

                            # Also create a stopping Source Breakpoint at
                            # mpi_halo.c:110 via ECC so both Hit History and
                            # Snapshots capture a live event-point hit after T0
                            # -> T1 completes
                            bp_btn = _find_ecc_sidebar_button(ecc_dlg2, "Breakpoints")
                            invoke_action(bp_btn, "Press")
                            time.sleep(0.15)
                            ep_bp_dlg = _open_create_event_point_from_ecc(session, ecc_dlg2)
                            bp_edits = [
                                e
                                for e in find_all(ep_bp_dlg, role="text", max_depth=12)
                                if "showing" in get_state_names(e) and is_enabled(e)
                            ]
                            self.assertTrue(bp_edits, "Expected File and line input in Source Breakpoint dialog")
                            set_text(bp_edits[0], f"{mpi_src}:110")
                            # Enable Capture stack action checkbox if visible
                            # so Snapshots records captured frames too
                            for cb in find_all(ep_bp_dlg, role="check box", max_depth=12):
                                if "showing" in get_state_names(cb) and is_enabled(cb) and "stack" in _safe_node_name(cb).lower():
                                    if not is_checked(cb):
                                        invoke_action(cb, "Press")
                                        time.sleep(0.08)
                                    break
                            create_bp_btn = find_first(ep_bp_dlg, role="button", name="Create Event Point", max_depth=10)
                            self.assertIsNotNone(create_bp_btn)
                            invoke_action(create_bp_btn, "Press")
                            wait_for(
                                lambda: find_visible_dialog(session.app, session.frame, title_contains="Create Event Point")
                                is None,
                                timeout=4.0,
                                interval=0.08,
                                description="Source Breakpoint Create Event Point dialog closed",
                            )
                            time.sleep(0.25)
                            _close_ecc_dialog(session.app, session.frame, ecc_dlg2)
                        finally:
                            _finish_helper(ecc_h2)

                        # Continue both ranks through T0 (line 56) -> T1 (line
                        # 70) -> stopping BP (line 110)
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.8)
                        wait_for(
                            lambda: is_enabled(step_over),
                            timeout=20.0,
                            interval=0.25,
                            description="2-rank MPI stopped at mpi_halo.c:110 after paired Timepoint T0 -> T1",
                        )
                        time.sleep(0.5)

                        # 3. Reopen ECC and assert Timing Metrics, Hit History
                        # (+ filter), and Snapshots populated
                        ecc_dlg3, ecc_h3 = _open_menu_dialog(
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
                            # Verify Paired Timepoint Timing Metrics tab
                            # populated
                            tp_btn3 = _find_ecc_sidebar_button(ecc_dlg3, "Timepoints")
                            invoke_action(tp_btn3, "Press")
                            time.sleep(0.2)
                            # Select first Timepoint table row (TM-001) so
                            # detail card displays Timing Metrics tab
                            tp_cell = wait_for(
                                lambda: next(
                                    (
                                        c
                                        for c in find_all(ecc_dlg3, role="table cell", max_depth=10)
                                        if "showing" in get_state_names(c)
                                        and ("tm-" in _safe_node_name(c).lower() or "mpi_halo.c" in _safe_node_name(c).lower())
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.1,
                                description="Paired Timepoint row in ECC Timepoints table",
                            )
                            if find_first(ecc_dlg3, role="page tab", name="Timing Metrics", max_depth=10) is None or "showing" not in get_state_names(
                                find_first(ecc_dlg3, role="page tab", name="Timing Metrics", max_depth=10)
                            ):
                                import pyatspi  # type: ignore[import-not-found]

                                ecc_wid3 = _find_ecc_x11_window_id(session.pid)
                                if ecc_wid3:
                                    subprocess.run(["xdotool", "windowactivate", "--sync", ecc_wid3], shell=False, check=False)
                                    time.sleep(0.1)
                                tcext = tp_cell.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                                if tcext.x > 0 and tcext.y > 0 and tcext.width > 0 and tcext.height > 0:
                                    subprocess.run(
                                        [
                                            "xdotool",
                                            "mousemove",
                                            "--sync",
                                            str(int(tcext.x + tcext.width // 2)),
                                            str(int(tcext.y + tcext.height // 2)),
                                            "click",
                                            "1",
                                        ],
                                        shell=False,
                                        check=False,
                                    )
                            time.sleep(0.2)
                            tm_tab = wait_for(
                                lambda: next(
                                    (
                                        t
                                        for t in find_all(ecc_dlg3, role="page tab", name="Timing Metrics", max_depth=10)
                                        if "showing" in get_state_names(t)
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.1,
                                description="'Timing Metrics' tab visible for selected Timepoint",
                            )
                            invoke_action(tm_tab, "Press")
                            time.sleep(0.2)

                            def _read_timing_metrics() -> dict[str, Any] | None:
                                labels = [
                                    _safe_node_name(lbl).strip()
                                    for lbl in find_all(ecc_dlg3, role="label", max_depth=12)
                                    if "showing" in get_state_names(lbl) and _safe_node_name(lbl).strip()
                                ]
                                cells = [
                                    _safe_node_name(c).strip()
                                    for c in find_all(ecc_dlg3, role="table cell", max_depth=12)
                                    if "showing" in get_state_names(c) and _safe_node_name(c).strip()
                                ]
                                return parse_timepoint_elapsed_metrics("\n".join(labels), cells)

                            tm_metrics = wait_for(
                                _read_timing_metrics,
                                timeout=6.0,
                                interval=0.2,
                                description="Populated elapsed Timing Metrics for paired Timepoint T0 -> T1",
                            )
                            self.assertGreaterEqual(tm_metrics["samples"], 1)
                            self.assertGreaterEqual(tm_metrics["avg_ms"], 0.0)
                            rows.append(
                                {
                                    "section": "Paired Timepoint Metrics",
                                    "controls_found": 3,
                                    "exercised": 3,
                                    "skipped": 0,
                                    "status": "PASS",
                                }
                            )

                            # Verify Hit History table populated and filter
                            # works cleanly
                            hh_btn = _find_ecc_sidebar_button(ecc_dlg3, "Hit History")
                            invoke_action(hh_btn, "Press")
                            time.sleep(0.2)

                            def _visible_table_nonempty_cells(
                                root: Any,
                            ) -> list[str]:
                                tbl = next(
                                    (
                                        t
                                        for t in find_all(root, role="table", max_depth=10)
                                        if "showing" in get_state_names(t)
                                    ),
                                    None,
                                )
                                if tbl is None:
                                    return []
                                return [
                                    _safe_node_name(c).strip()
                                    for c in find_all(tbl, role="table cell", max_depth=4)
                                    if _safe_node_name(c).strip()
                                ]

                            hh_cells = wait_for(
                                lambda: (c if (c := _visible_table_nonempty_cells(ecc_dlg3)) else None),
                                timeout=5.0,
                                interval=0.15,
                                description="Populated ECC Hit History table cells",
                            )
                            self.assertTrue(
                                any(re.search(r"\b(?:BP|TM)-\d+\b", c) for c in hh_cells),
                                f"Expected event-point code (BP-/TM-) in Hit History table, got: {hh_cells[:15]}",
                            )

                            hh_filter = wait_for(
                                lambda: next(
                                    (
                                        e
                                        for e in find_all(ecc_dlg3, role="text", max_depth=10)
                                        if "showing" in get_state_names(e) and "editable" in get_state_names(e)
                                    ),
                                    None,
                                ),
                                timeout=4.0,
                                interval=0.08,
                                description="Hit History filter input",
                            )
                            # Filter to non-matching token -> table empties
                            # cleanly
                            set_text(hh_filter, "ZZZ_NO_MATCH_9999")
                            wait_for(
                                lambda: len(_visible_table_nonempty_cells(ecc_dlg3)) == 0,
                                timeout=3.0,
                                interval=0.1,
                                description="Hit History filtered down to 0 rows for unmatched query",
                            )
                            # Filter to first observed event code -> matching
                            # rows appear
                            first_code = next(c for c in hh_cells if re.search(r"\b(?:BP|TM)-\d+\b", c))
                            set_text(hh_filter, first_code)
                            filtered_cells = wait_for(
                                lambda: (c if (c := _visible_table_nonempty_cells(ecc_dlg3)) else None),
                                timeout=3.0,
                                interval=0.1,
                                description=f"Hit History filtered cleanly for {first_code}",
                            )
                            self.assertTrue(any(first_code in c for c in filtered_cells))
                            # Clear filter -> full history restored
                            set_text(hh_filter, "")
                            restored_cells = wait_for(
                                lambda: (
                                    c
                                    if len((c := _visible_table_nonempty_cells(ecc_dlg3))) >= len(hh_cells)
                                    else None
                                ),
                                timeout=3.0,
                                interval=0.1,
                                description="Hit History restored after clearing filter",
                            )
                            self.assertGreaterEqual(len(restored_cells), len(hh_cells))
                            rows.append(
                                {
                                    "section": "Hit History & Filter",
                                    "controls_found": 2,
                                    "exercised": 4,
                                    "skipped": 0,
                                    "status": "PASS",
                                }
                            )

                            # Verify Snapshots table populated
                            snap_btn = _find_ecc_sidebar_button(ecc_dlg3, "Snapshots")
                            invoke_action(snap_btn, "Press")
                            time.sleep(0.2)
                            snap_cells = wait_for(
                                lambda: (c if (c := _visible_table_nonempty_cells(ecc_dlg3)) else None),
                                timeout=5.0,
                                interval=0.15,
                                description="Populated ECC Snapshots table cells",
                            )
                            self.assertTrue(
                                any(re.search(r"\b(?:BP|TM)-\d+\b", c) for c in snap_cells),
                                f"Expected event-point code in Snapshots table, got: {snap_cells[:12]}",
                            )
                            rows.append(
                                {
                                    "section": "Snapshots Table",
                                    "controls_found": 1,
                                    "exercised": 1,
                                    "skipped": 0,
                                    "status": "PASS",
                                }
                            )

                            _close_ecc_dialog(session.app, session.frame, ecc_dlg3)
                        finally:
                            _finish_helper(ecc_h3)
                    finally:
                        _stop_session_if_active(session.frame)

                self.assertEqual(find_child_debugger_pids(session.pid, direct_only=False), [])
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

        print(f"\n[ecc] Deep ECC Verification Summary:\n{format_ecc_coverage_report(rows)}", flush=True)
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes detected: {leaked}")
