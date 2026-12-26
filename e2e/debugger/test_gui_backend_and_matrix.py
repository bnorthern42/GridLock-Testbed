"""Live pyatspi GUI tests for build/matrix/ runtime binaries and GDB/MI vs
LLDB-DAP parity.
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
from typing import Any, Callable, Mapping, Sequence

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
from e2e.debugger.backend_matrix_helpers import (  # noqa: E402, F401
    _call_stack_non_empty,
    _count_new_orphans,
    _count_register_hex_cells,
    _dismiss_dialog,
    _find_app_dialogs,
    _find_debugger_engine_combo,
    _find_disasm_hex,
    _finish_helper,
    _is_executable_file,
    _is_mpi_matrix_target,
    _live_prereqs,
    _read_call_stack_thread_labels,
    _read_current_pc,
    _read_register_cells,
    _read_variable_cells,
    _safe_role_name,
    _select_preferences_category,
    _snapshot_debugger_pids,
    _stop_if_active,
    _trigger_menu_subprocess,
    ALL_DEBUGGER_COMMS,
    assert_expected_debugger_backend,
    assert_pc_changed,
    build_parity_targets,
    count_live_threads_from_labels,
    detect_lldb_dap,
    discover_matrix_targets,
    EXPECTED_BACKEND_COMMS,
    EXPECTED_MATRIX_PROFILES,
    extract_pc_from_register_cells,
    find_descendant_process_comms,
    format_matrix_parity_table,
    HEX_ADDR_RE,
    NON_EXECUTABLE_SUFFIXES,
    ORPHAN_COMM_NAMES,
    PC_REGISTER_NAMES,
    resolve_required_lldb_dap,
    should_require_lldb_dap,
    THREAD_ID_RE,
    verify_cpp23_stl_inspection,
    write_backend_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_node_name,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiBackendAndMatrixLive(unittest.TestCase):
    """Live AT-SPI2 tests for build/matrix/ runtime profiles and GDB/MI vs
    LLDB-DAP parity.
    """

    def _run_debug_smoke_pass(
        self,
        *,
        gridlock_bin: str,
        workspace: Path,
        target: str | Path,
        cfg_dir: Path,
        extra_args: list[str],
        breakpoint_symbol: str,
        set_single_rank: bool,
        do_step_over: bool,
        kind: str,
        label: str,
        backend: str,
        check_threads: bool = False,
        check_stl_vars: bool = False,
        capture_error: bool = False,
    ) -> dict[str, Any]:
        row: dict[str, Any] = {
            "kind": kind,
            "name": label,
            "backend": backend,
            "proc": "-",
            "stopped": False,
            "disasm": "-",
            "registers": 0,
            "orphans": 0,
            "status": "FAIL",
            "error": "",
        }
        before_pids = _snapshot_debugger_pids()
        launch_args = [*extra_args, "--config-dir", str(cfg_dir)]

        with GridLockSession(
            gridlock_bin=gridlock_bin,
            workspace=workspace,
            target=target,
            extra_args=launch_args,
            timeout=18.0,
            artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
        ) as session:
            try:
                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, f"Main Toolbar not found for {label}")

                if set_single_rank:
                    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                    if spin is not None:
                        set_spin_value(spin, 1)

                bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                bp_tree = find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
                self.assertIsNotNone(bp_edit, f"Function breakpoint symbol input missing for {label}")
                self.assertIsNotNone(bp_add, f"+ Add breakpoint button missing for {label}")
                self.assertIsNotNone(bp_tree, f"Breakpoints list tree missing for {label}")
                set_text(bp_edit, breakpoint_symbol)
                invoke_action(bp_add, "Press")
                wait_for(
                    lambda: any(
                        breakpoint_symbol in _safe_node_name(c)
                        for c in find_all(bp_tree, role="table cell", max_depth=4)
                    ),
                    timeout=6.0,
                    interval=0.1,
                    description=f"Breakpoints list commit for '{breakpoint_symbol}' ({label})",
                )

                run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                self.assertIsNotNone(run_btn)
                self.assertIsNotNone(step_over)
                invoke_action(run_btn)

                # Observe /proc descendants of session.proc.pid and strictly
                # assert the active debugger binary.
                def _poll_debugger_descendants() -> list[tuple[int, str]] | None:
                    descs = find_descendant_process_comms(session.pid)
                    if any(comm.strip().lower() in ALL_DEBUGGER_COMMS for _, comm in descs):
                        return descs
                    return None

                observed_descs = wait_for(
                    _poll_debugger_descendants,
                    timeout=8.0,
                    interval=0.1,
                    description=f"/proc debugger child under PID {session.pid} for {label} ({backend})",
                )
                matched_dbg = assert_expected_debugger_backend(observed_descs, backend)
                row["proc"] = ",".join(sorted({comm for _, comm in matched_dbg}))

                wait_for(
                    lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                    timeout=18.0,
                    interval=0.2,
                    description=f"{label} ({backend}) stopped at '{breakpoint_symbol}' with call stack",
                )
                row["stopped"] = True

                # Re-verify /proc debugger binary while actively paused (guards
                # against backend respawn).
                paused_descs = find_descendant_process_comms(session.pid)
                matched_paused = assert_expected_debugger_backend(paused_descs, backend)
                row["proc"] = ",".join(sorted({comm for _, comm in matched_paused}))

                dbg_btn = find_first(tb, role="check box", name="DEBUG", max_depth=2)
                self.assertIsNotNone(dbg_btn)
                invoke_action(dbg_btn, "Press")
                wait_for(lambda: is_checked(dbg_btn), timeout=3.0, interval=0.05, description="DEBUG active")

                disasm_addr = wait_for(
                    lambda: _find_disasm_hex(session.frame),
                    timeout=6.0,
                    interval=0.15,
                    description=f"DISASM hex address for {label} ({backend})",
                )
                row["disasm"] = disasm_addr

                reg_hex_count = wait_for(
                    lambda: (c if (c := _count_register_hex_cells(session.frame)) > 0 else None),
                    timeout=8.0,
                    interval=0.2,
                    description=f"Registers hex values for {label} ({backend})",
                )
                row["registers"] = reg_hex_count

                if check_threads:
                    thread_labels = wait_for(
                        lambda: (
                            lbls
                            if count_live_threads_from_labels(
                                lbls := _read_call_stack_thread_labels(session.frame)
                            )
                            >= 2
                            else None
                        ),
                        timeout=8.0,
                        interval=0.2,
                        description=f">=2 live OpenMP threads in Call Stack for {label} ({backend})",
                    )
                    self.assertGreaterEqual(
                        count_live_threads_from_labels(thread_labels),
                        2,
                        f"Expected >=2 live threads for {label} ({backend}), saw: {thread_labels}",
                    )
                    # Lock sibling OpenMP threads during Step Over under GDB so
                    # another worker
                    # thread does not immediately re-hit the shared entry
                    # breakpoint at the same PC.
                    if do_step_over and backend == "gdb":
                        from e2e.debugger.test_gui_debugger_edge_cases import _send_gdb_cmd

                        _send_gdb_cmd(session.frame, "set scheduler-locking on", wait_s=0.35)

                if check_stl_vars:
                    var_cells = wait_for(
                        lambda: (
                            vc
                            if any(
                                tok in " | ".join(vc)
                                for tok in ("GridField<double>", "std::vector", "std::map", "std::expected")
                            )
                            else None
                        )
                        if (vc := _read_variable_cells(session.frame))
                        else None,
                        timeout=8.0,
                        interval=0.2,
                        description=f"C++23 STL/template variables populated for {label} ({backend})",
                    )
                    watch_panel = find_first(session.frame, role="panel", name="Watch", max_depth=3)
                    self.assertIsNotNone(watch_panel, f"Watch dock not found for {label} ({backend})")
                    w_edit = find_first(watch_panel, role="text", name="Watch expression", max_depth=6)
                    w_add = find_first(watch_panel, role="button", name="+ Watch", max_depth=6)
                    self.assertIsNotNone(w_edit, f"Watch expression input missing for {label} ({backend})")
                    self.assertIsNotNone(w_add, f"+ Watch button missing for {label} ({backend})")
                    set_text(w_edit, "this->cells_.size()")
                    invoke_action(w_add, "Press")

                    def _check_watch_ready() -> list[str] | None:
                        wc = [_safe_node_name(c) for c in find_all(watch_panel, role="table cell", max_depth=6)]
                        ok, _detail = verify_cpp23_stl_inspection(var_cells, wc)
                        return wc if ok else None

                    watch_cells = wait_for(
                        _check_watch_ready,
                        timeout=8.0,
                        interval=0.2,
                        description=f"C++23 STL watch evaluation this->cells_.size()==16 for {label} ({backend})",
                    )
                    stl_ok, stl_detail = verify_cpp23_stl_inspection(var_cells, watch_cells)
                    self.assertTrue(stl_ok, f"{label} ({backend}): {stl_detail}")

                if do_step_over:
                    pc_before = wait_for(
                        lambda: _read_current_pc(session.frame),
                        timeout=5.0,
                        interval=0.1,
                        description=f"$pc before Step Over for {label} ({backend})",
                    )
                    invoke_action(step_over)
                    pc_after = wait_for(
                        lambda: (
                            cur_pc
                            if is_enabled(step_over)
                            and _call_stack_non_empty(session.frame)
                            and (cur_pc := _read_current_pc(session.frame)) is not None
                            and int(cur_pc, 16) != int(pc_before, 16)
                            else None
                        ),
                        timeout=10.0,
                        interval=0.15,
                        description=f"{label} ({backend}) Step Over $pc change from {pc_before}",
                    )
                    assert_pc_changed(pc_before, pc_after, context=f"{label} ({backend})")

                _stop_if_active(session.frame)
                row["status"] = "PASS"
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"
                row["status"] = f"FAIL ({type(exc).__name__})"
                if not capture_error:
                    raise
            finally:
                _stop_if_active(session.frame)

        leftover = _count_new_orphans(before_pids, grace_timeout=3.0)
        row["orphans"] = len(leftover)
        if leftover:
            row["status"] = f"FAIL (orphans:{len(leftover)})"
        return row

    def test_runtime_matrix_binaries(self) -> None:
        discovered = discover_matrix_targets(REPO_ROOT)
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        rows: list[dict[str, Any]] = []
        built_profiles = {item["profile"] for item in discovered}

        with tempfile.TemporaryDirectory(prefix="gridlock-matrix-e2e-") as tmp:
            for idx, spec in enumerate(discovered):
                cfg_dir = Path(tmp) / f"cfg_{idx}"
                ws_dir = Path(tmp) / f"ws_{idx}"
                ws_dir.mkdir(parents=True, exist_ok=True)
                write_backend_config(
                    cfg_dir,
                    "gdb",
                    default_ranks=2 if spec["is_mpi"] else 1,
                    workspace_dir=ws_dir,
                )
                abs_target = REPO_ROOT / spec["target"]
                local_target = ws_dir / abs_target.name
                shutil.copy2(abs_target, local_target)
                row = self._run_debug_smoke_pass(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_dir,
                    target=local_target,
                    cfg_dir=cfg_dir,
                    extra_args=list(spec["extra_args"]),
                    breakpoint_symbol=spec["breakpoint"],
                    set_single_rank=not spec["is_mpi"],
                    do_step_over=False,
                    kind="matrix",
                    label=f"{spec['profile']}/{spec['binary_name']}",
                    backend="gdb",
                )
                rows.append(row)

        for expected in EXPECTED_MATRIX_PROFILES:
            if expected not in built_profiles:
                rows.append(
                    {
                        "kind": "matrix",
                        "name": expected,
                        "backend": "-",
                        "proc": "-",
                        "stopped": False,
                        "disasm": "-",
                        "registers": 0,
                        "orphans": 0,
                        "status": "SKIP (not built)",
                    }
                )

        print(f"\n{format_matrix_parity_table(rows)}\n", flush=True)
        if not discovered:
            self.skipTest("No compiled binaries under build/matrix/ on this host")

        for r in rows:
            if not str(r["status"]).startswith("SKIP"):
                self.assertEqual(r["status"], "PASS", f"Matrix run failed: {r}")
                self.assertEqual(r["orphans"], 0, f"Orphan processes detected: {r}")

    def test_backend_parity_gdb_vs_lldb_dap(self) -> None:
        parity_targets = build_parity_targets(REPO_ROOT)
        if not parity_targets:
            self.skipTest("No parity binaries (c17_demo, cpp23_demo, hpc_c_omp_parallel) built on this host")

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None
        lldb_dap_bin, lldb_err = resolve_required_lldb_dap()
        if lldb_err is not None:
            self.fail(lldb_err)

        rows: list[dict[str, Any]] = []
        primary_bin = parity_targets[0]["path"]

        with tempfile.TemporaryDirectory(prefix="gridlock-parity-e2e-") as tmp:
            # 1. Verify Edit -> Preferences... -> Debugger engine selector
            # reflects canonical schema v1 config
            pref_cfg = Path(tmp) / "cfg_prefs"
            pref_ws = Path(tmp) / "ws_prefs"
            pref_ws.mkdir(parents=True, exist_ok=True)
            pref_bin = pref_ws / primary_bin.name
            shutil.copy2(primary_bin, pref_bin)
            write_backend_config(
                pref_cfg,
                "lldb-dap",
                dap_adapter_path=lldb_dap_bin or "lldb-dap",
                default_ranks=1,
                workspace_dir=pref_ws,
            )
            prev_qpa = os.environ.get("QT_QPA_PLATFORM")
            use_xcb = bool(os.environ.get("DISPLAY") and shutil.which("xdotool"))
            if use_xcb:
                os.environ["QT_QPA_PLATFORM"] = "xcb"
            try:
                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=pref_ws,
                    target=pref_bin,
                    extra_args=["--config-dir", str(pref_cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    helper = _trigger_menu_subprocess(session.pid, "Edit", "Preferences...")
                    try:
                        dlg = wait_for(
                            lambda: (ds[0] if (ds := _find_app_dialogs(session.app)) else None),
                            timeout=6.0,
                            interval=0.1,
                            description="Preferences dialog opened",
                        )
                        _select_preferences_category(dlg, "Debugger", pid=session.pid)

                        def _find_engine_combo_once() -> tuple[Any, list[str]] | None:
                            combo, items = _find_debugger_engine_combo(dlg)
                            if combo is not None:
                                return combo, items
                            return None

                        eng_combo, eng_items = wait_for(
                            _find_engine_combo_once,
                            timeout=5.0,
                            interval=0.15,
                            description="Preferences -> Debugger engine combo box",
                        )
                        self.assertIsNotNone(eng_combo, "Debugger Engine combo box not found in Preferences -> Debugger")
                        combo_label = _safe_node_name(eng_combo).strip()
                        self.assertTrue(
                            "lldb-dap" in combo_label.lower()
                            or any("lldb-dap" in it.lower() for it in eng_items),
                            f"Expected LLVM LLDB-DAP option in Debugger Engine combo (name={combo_label!r}, items={eng_items})",
                        )
                        if combo_label:
                            self.assertIn(
                                "lldb-dap",
                                combo_label.lower(),
                                f"Expected Debugger Engine combo to reflect canonical lldb-dap config, got {combo_label!r}",
                            )
                        _dismiss_dialog(session.app, dlg)
                    finally:
                        _finish_helper(helper)
            finally:
                if prev_qpa is None:
                    os.environ.pop("QT_QPA_PLATFORM", None)
                else:
                    os.environ["QT_QPA_PLATFORM"] = prev_qpa

            # 2. Run GDB/MI vs LLDB-DAP parity across c17_demo, cpp23_demo
            # (STL/templates), and multi-threaded OpenMP
            for idx, spec in enumerate(parity_targets):
                target_bin = spec["path"]
                target_label = f"build/bin/{spec['name']}"

                # GDB/MI pass (Breakpoints list commit + /proc gdb + Step Over
                # $pc + threads/STL + zero orphans)
                cfg_gdb = Path(tmp) / f"cfg_gdb_{idx}"
                ws_gdb = Path(tmp) / f"ws_gdb_{idx}"
                ws_gdb.mkdir(parents=True, exist_ok=True)
                local_gdb_bin = ws_gdb / target_bin.name
                shutil.copy2(target_bin, local_gdb_bin)
                write_backend_config(cfg_gdb, "gdb", default_ranks=1, workspace_dir=ws_gdb)
                gdb_row = self._run_debug_smoke_pass(
                    gridlock_bin=gridlock_bin,
                    workspace=ws_gdb,
                    target=local_gdb_bin,
                    cfg_dir=cfg_gdb,
                    extra_args=list(spec["extra_args"]),
                    breakpoint_symbol=spec["breakpoint"],
                    set_single_rank=True,
                    do_step_over=True,
                    kind="parity",
                    label=target_label,
                    backend="gdb",
                    check_threads=bool(spec.get("check_threads", False)),
                    check_stl_vars=bool(spec.get("check_stl_vars", False)),
                    capture_error=True,
                )
                rows.append(gdb_row)

                # LLDB-DAP pass if lldb-dap / lldb-vscode is installed
                if lldb_dap_bin:
                    cfg_dap = Path(tmp) / f"cfg_dap_{idx}"
                    ws_dap = Path(tmp) / f"ws_dap_{idx}"
                    ws_dap.mkdir(parents=True, exist_ok=True)
                    local_dap_bin = ws_dap / target_bin.name
                    shutil.copy2(target_bin, local_dap_bin)
                    write_backend_config(
                        cfg_dap,
                        "lldb-dap",
                        dap_adapter_path=lldb_dap_bin,
                        default_ranks=1,
                        workspace_dir=ws_dap,
                    )
                    dap_row = self._run_debug_smoke_pass(
                        gridlock_bin=gridlock_bin,
                        workspace=ws_dap,
                        target=local_dap_bin,
                        cfg_dir=cfg_dap,
                        extra_args=list(spec["extra_args"]),
                        breakpoint_symbol=spec["breakpoint"],
                        set_single_rank=True,
                        do_step_over=True,
                        kind="parity",
                        label=target_label,
                        backend="lldb-dap",
                        check_threads=bool(spec.get("check_threads", False)),
                        check_stl_vars=bool(spec.get("check_stl_vars", False)),
                        capture_error=True,
                    )
                    rows.append(dap_row)
                else:
                    rows.append(
                        {
                            "kind": "parity",
                            "name": target_label,
                            "backend": "lldb-dap",
                            "proc": "-",
                            "stopped": False,
                            "disasm": "-",
                            "registers": 0,
                            "orphans": 0,
                            "status": "SKIP (lldb-dap missing)",
                            "error": "",
                        }
                    )

        print(f"\n{format_matrix_parity_table(rows)}\n", flush=True)
        failures: list[str] = []
        for r in rows:
            if not str(r["status"]).startswith("SKIP"):
                if r["status"] != "PASS":
                    failures.append(f"{r['name']} [{r['backend']} proc={r['proc']}]: {r.get('error') or r['status']}")
                self.assertEqual(r["orphans"], 0, f"Orphan processes detected: {r}")
        if failures:
            self.fail("Backend parity failures:\n  - " + "\n  - ".join(failures))


if __name__ == "__main__":
    unittest.main()
