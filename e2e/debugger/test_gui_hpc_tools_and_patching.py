"""Live pyatspi GUI tests for GridLock HPC inspection tabs, rank diff, Caliper, MI
trace export, and patch safety.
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
from e2e.debugger.hpc_tools_helpers import (  # noqa: E402, F401
    _call_stack_non_empty,
    _click_dialog_button_async,
    _click_sibling_button_async,
    _complete_save_dialog_to_path,
    _dismiss_dialog,
    _ensure_bottom_category_checked,
    _find_disasm_hex,
    _find_visible_dialogs,
    _finish_helper,
    _get_bottom_tab_strip,
    _is_showing,
    _live_prereqs,
    _norm_ws,
    _read_node_text,
    _safe_role_name,
    _SCI_FLOAT_PAT,
    _select_bottom_tab,
    _stop_if_active,
    _trigger_menu_subprocess,
    ARRAY_PLOT_STATS_RE,
    check_decluttered_register_columns,
    check_trace_sanitized,
    check_trace_secrets_redacted,
    check_widget_bounds_no_clip_or_overlap,
    find_caliper_fixtures,
    GDB_HEX_BYTE_RE,
    HEX_ADDR_RE,
    HEX_PAIR_RE,
    MEM_DIFF_COUNT_RE,
    MEM_DIFF_OFFSET_PAIR_RE,
    MEM_DIFF_OFFSET_PIPE_RE,
    MEM_DIFF_TAB_COUNT_RE,
    MEMVIEW_ROW_RE,
    parse_array_plot_stats,
    parse_gdb_hex_bytes,
    parse_gdb_x16_bytes_at,
    parse_mem_diff_has_divergence,
    parse_memview_hex_bytes,
    parse_struct_layout_summary,
    SKIP_WALK_DIRS,
    STRUCT_LAYOUT_SUMMARY_RE,
    TAB_CATEGORY_MAP,
    USER_HOME_PATH_RE,
    verify_evaluator_output,
)
from e2e.debugger.hpc_tools_mpi_phases import (  # noqa: E402
    run_binary_patch_and_revert_phase,
    run_compare_ranks_and_thread_diff_phase,
    run_memory_view_and_smaps_phase,
)
from e2e.debugger.hpc_tools_asm_cases import (  # noqa: E402
    HpcToolsAsmCasesMixin,
)
from e2e.debugger.hpc_tools_simd_cases import (  # noqa: E402
    HpcToolsSimdCasesMixin,
)
from e2e.debugger.hpc_tools_visualizer_cases import (  # noqa: E402
    HpcToolsVisualizerCasesMixin,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiHpcToolsAndPatchingLive(
    HpcToolsSimdCasesMixin,
    HpcToolsAsmCasesMixin,
    HpcToolsVisualizerCasesMixin,
    unittest.TestCase,
):
    """Live AT-SPI2 tests for MPI inspection tabs, Compare Ranks, Caliper, MI
    trace export, and patch safety.
    """

    def test_live_mpi_inspection_tabs_compare_ranks_patch_safety_and_trace_export(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        src_mpi_bin = REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo"

        from e2e.chrome.test_gui_chrome_and_menus import _find_x11_window_id
        from e2e.debugger.test_gui_debugger_edge_cases import _send_gdb_cmd

        secret_token = "e2e_secret_api_token_98765"
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if shutil.which("xdotool"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-hpc-tools-") as tmp:
                tmp_path = Path(tmp)
                cfg_dir = tmp_path / "cfg"
                ws_dir = tmp_path / "ws"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                ws_dir.mkdir(parents=True, exist_ok=True)

                # Copy target binary into temp dir so tracked build/bin/ is
                # never touched
                tmp_mpi_bin = tmp_path / "hpc_c_mpi_halo"
                shutil.copy2(src_mpi_bin, tmp_mpi_bin)
                trace_file = tmp_path / "sanitized_trace.mi.log"

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=tmp_mpi_bin,
                    extra_args=[
                        "--ranks",
                        "2",
                        "--config-dir",
                        str(cfg_dir),
                        "--export-mi-trace",
                        str(trace_file),
                    ],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    try:
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        self.assertIsNotNone(tb, "Main Toolbar not found")

                        # Add breakpoint on main and run 2-rank MPI session
                        bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                        bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                        bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                        self.assertIsNotNone(bp_edit)
                        self.assertIsNotNone(bp_add)
                        set_text(bp_edit, "main")
                        invoke_action(bp_add, "Press")

                        run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                        step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                        self.assertIsNotNone(run_btn)
                        self.assertIsNotNone(step_over)
                        invoke_action(run_btn)

                        wait_for(
                            lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                            timeout=18.0,
                            interval=0.2,
                            description="2-rank MPI session stopped at main",
                        )

                        # Send a secret env var via GDB Console so it enters
                        # the MI transcript for redaction check
                        _send_gdb_cmd(session.frame, f"set environment API_KEY={secret_token}", wait_s=0.35)

                        # 1. Binary patch safety + REAL live instruction patch
                        # & revert on temp binary
                        disasm_addr = run_binary_patch_and_revert_phase(
                            self,
                            session,
                            tb,
                            find_x11_window_id=_find_x11_window_id,
                            send_gdb_cmd=_send_gdb_cmd,
                        )

                        # 2. Memory View tab: verify Read hex bytes match live
                        # GDB x/16xb, export CSV + binary dumps, and inspect
                        # LIBRARY MEMORY MAP (/proc/smaps).
                        run_memory_view_and_smaps_phase(
                            self,
                            session,
                            tmp_path,
                            disasm_addr,
                            send_gdb_cmd=_send_gdb_cmd,
                        )

                        # 3. Evaluator tab: evaluate '1 + 2' AND a mutating
                        # expression ('argc = 42', then read 'argc')
                        _select_bottom_tab(session.frame, "Evaluator")
                        eval_btn = wait_for(
                            lambda: find_first(session.frame, role="button", name="Evaluate", max_depth=10),
                            timeout=4.0,
                            interval=0.1,
                            description="Evaluator Evaluate button",
                        )
                        eval_prompt_parent = eval_btn.parent
                        eval_input = (
                            find_first(eval_prompt_parent, role="text", max_depth=3)
                            if eval_prompt_parent is not None
                            else None
                        )
                        self.assertIsNotNone(eval_input, "Evaluator expression input not found")
                        set_text(eval_input, "1 + 2")
                        invoke_action(eval_btn, "Press")

                        eval_container = eval_prompt_parent.parent if eval_prompt_parent is not None else session.frame

                        def _evaluator_has_token(tok: str) -> str | None:
                            for tnode in find_all(eval_container, role="text", max_depth=5):
                                if tnode == eval_input:
                                    continue
                                content = _read_node_text(tnode)
                                if verify_evaluator_output(content, tok):
                                    return content
                            return None

                        eval_out = wait_for(
                            lambda: _evaluator_has_token("3"),
                            timeout=8.0,
                            interval=0.2,
                            description="Evaluator result containing '3' for '1 + 2'",
                        )
                        self.assertTrue(verify_evaluator_output(eval_out, "3"))

                        # Mutating expression: save argc, mutate argc = 42,
                        # read back argc, then restore
                        orig_argc_out = _send_gdb_cmd(session.frame, "print argc", wait_s=0.3)
                        orig_argc_m = re.search(r"=\s*(\d+)", orig_argc_out)
                        orig_argc = orig_argc_m.group(1) if orig_argc_m else "1"
                        _select_bottom_tab(session.frame, "Evaluator")
                        set_text(eval_input, "argc = 42")
                        invoke_action(eval_btn, "Press")
                        wait_for(
                            lambda: _evaluator_has_token("42"),
                            timeout=8.0,
                            interval=0.2,
                            description="Evaluator mutating expression 'argc = 42' => 42",
                        )
                        verify_mut = _send_gdb_cmd(session.frame, "print argc", wait_s=0.35)
                        self.assertTrue(
                            verify_evaluator_output(verify_mut, "42"),
                            f"Expected mutated argc == 42 in live GDB, got: {verify_mut!r}",
                        )
                        _send_gdb_cmd(session.frame, f"set var argc = {orig_argc}", wait_s=0.25)

                        # 4. MPI Diagnostics, OpenMP Inspector, OS Threads
                        # Locks tabs while paused
                        for tab_label in ("MPI Diagnostics", "OpenMP Inspector", "OS Threads Locks"):
                            tab_node, matched = _select_bottom_tab(session.frame, tab_label)
                            self.assertTrue(bool(matched))
                            self.assertIsNotNone(tab_node)
                            time.sleep(0.15)

                        # 5. Advance to mpi_halo.c:70 (MPI_Barrier) where Rank
                        # 0 vs Rank 1 have real divergent memory (&dom),
                        # then run Compare Ranks / Diff Ranks and verify
                        # divergence is rendered.
                        run_compare_ranks_and_thread_diff_phase(
                            self,
                            session,
                            tb,
                            step_over,
                            send_gdb_cmd=_send_gdb_cmd,
                        )

                        # Stop active debug session cleanly, then trigger File
                        # -> Exit and confirm
                        # so QCoreApplication::aboutToQuit flushes
                        # --export-mi-trace to trace_file.
                        _stop_if_active(session.frame)
                        exit_helper = _trigger_menu_subprocess(session.pid, "File", "Exit")
                        try:
                            deadline = time.monotonic() + 8.0
                            while session.proc.poll() is None and time.monotonic() < deadline:
                                for dlg in _find_visible_dialogs(session.app, session.frame):
                                    yes_btn = find_first(dlg, role="button", name="Yes", max_depth=6)
                                    if yes_btn is not None and is_enabled(yes_btn):
                                        try:
                                            invoke_action(yes_btn, "Press")
                                        except Exception:
                                            # Best-effort AT-SPI2/UI probe; continue
                                            # on transient error.
                                            pass
                                        break
                                time.sleep(0.1)
                            wait_for(
                                lambda: session.proc.poll() is not None,
                                timeout=5.0,
                                interval=0.1,
                                description="GridLock clean exit after --export-mi-trace",
                            )
                        finally:
                            _finish_helper(exit_helper)
                    finally:
                        _stop_if_active(session.frame)

                # 6. Verify sanitized GDB/MI trace export file created,
                # non-empty, home-sanitized, and secret-redacted
                self.assertTrue(trace_file.is_file(), f"Expected MI trace file at {trace_file}")
                trace_text = trace_file.read_text(encoding="utf-8", errors="replace")
                self.assertGreater(len(trace_text.strip()), 0, "Exported GDB/MI trace file is empty")
                sanitized_ok, leaks = check_trace_sanitized(trace_text)
                self.assertTrue(sanitized_ok, f"Unsanitized user-home path leaked in MI trace: {leaks[:5]}")
                secrets_ok, secret_leaks = check_trace_secrets_redacted(trace_text, [secret_token])
                self.assertTrue(
                    secrets_ok,
                    f"Secret env token leaked verbatim in exported MI trace: {secret_leaks}",
                )
                self.assertIn(
                    "API_KEY",
                    trace_text,
                    "Expected API_KEY set-environment command to be recorded in MI trace",
                )
                self.assertIn(
                    "<REDACTED>",
                    trace_text,
                    "Expected <REDACTED> placeholder for API_KEY value in exported MI trace",
                )
                print(
                    f"\n[hpc_tools] MI trace exported ({len(trace_text)} bytes, home_sanitized=True, secret_redacted=True); "
                    "live NOP patch+revert, Memory View, Evaluator ('1 + 2' => 3 & 'argc = 42' => 42), "
                    "MPI/OpenMP/Threads tabs, and Compare Ranks (&dom) verified.\n",
                    flush=True,
                )
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_caliper_and_mi_trace_menu_actions_accessible(self) -> None:
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        caliper_fixtures = find_caliper_fixtures(REPO_ROOT)

        with tempfile.TemporaryDirectory(prefix="gridlock-caliper-menu-") as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "cfg"
            ws_dir = tmp_path / "ws"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_dir.mkdir(parents=True, exist_ok=True)
            tmp_bin = tmp_path / "hpc_c_mpi_halo"
            shutil.copy2(REPO_ROOT / "build" / "bin" / "hpc_c_mpi_halo", tmp_bin)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=ws_dir,
                target=tmp_bin,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb, "Menu bar not found")
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2)
                self.assertIsNotNone(tools_menu, "Tools menu not found")

                caliper_item = find_first(
                    tools_menu, role="menu item", name="Open Caliper Report (.cali)...", max_depth=5
                )
                export_item = find_first(
                    tools_menu, role="menu item", name="Export Sanitized GDB/MI Trace...", max_depth=5
                )
                self.assertIsNotNone(caliper_item, "Tools -> Open Caliper Report (.cali)... not found")
                self.assertIsNotNone(export_item, "Tools -> Export Sanitized GDB/MI Trace... not found")
                self.assertTrue(is_enabled(caliper_item))
                self.assertTrue(is_enabled(export_item))

                # Select Caliper Report bottom tab to confirm viewer surface is
                # mounted & responsive
                cali_tab, matched_cali = _select_bottom_tab(session.frame, "Caliper Report")
                self.assertEqual(matched_cali, "Caliper Report")
                self.assertIsNotNone(cali_tab)

                # Open Caliper file dialog and dismiss cleanly if Qt renders it
                # in-app
                helper = _trigger_menu_subprocess(session.pid, "Tools", "Open Caliper Report (.cali)...")
                try:
                    time.sleep(0.5)
                    dlgs = _find_visible_dialogs(session.app, session.frame)
                    if dlgs:
                        _dismiss_dialog(session.app, session.frame, dlgs[0])
                finally:
                    _finish_helper(helper)

                if not caliper_fixtures:
                    print(
                        "[hpc_tools] Caliper .cali sample file load: SKIP (no *.cali fixtures in repo); "
                        "menu action & Caliper Report tab verified.",
                        flush=True,
                    )


if __name__ == "__main__":
    unittest.main()
