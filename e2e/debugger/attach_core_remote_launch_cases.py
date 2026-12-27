"""Launch configuration and build-output test cases for
e2e/debugger/test_gui_attach_core_and_remote.py.
"""

from __future__ import annotations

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
    GridLockSession,
    invoke_action,
    is_enabled,
    set_spin_value,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _dismiss_dialogs,
    _find_visible_dialogs,
    _finish_helper,
    _open_menu_dialog,
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.debugger.attach_core_remote_helpers import (  # noqa: E402, F401
    _close_gridlock_cleanly,
    _find_table_by_header_local,
    _is_showing,
    _select_bottom_build_tab,
    discover_intel_mpi_target,
    find_hydra_pmi_proxy_pids,
    find_stale_psm3_shm_entries,
    format_attach_remote_report,
    parse_build_error_line,
    verify_launch_config_toml,
    write_broken_c_fixture,
)
from e2e.debugger.test_gui_backend_and_matrix import (  # noqa: E402
    _call_stack_non_empty,
    find_descendant_process_comms,
    write_backend_config,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _stop_session_if_active,
)
from e2e.plugins.test_gui_workspace_trust import (  # noqa: E402
    write_trust_config,
)
from e2e.profiler.test_gui_caliper_reports import (  # noqa: E402
    _click_button_async,
)
from e2e.pyatspi_smoke import _safe_node_name  # noqa: E402
from e2e.vcs.test_gui_git_vcs import _read_text_node  # noqa: E402


class AttachCoreRemoteLaunchCasesMixin:
    """Launch config, build error jump, and Intel MPI cases for
    AttachCoreAndRemoteLiveTests.
    """

    def test_04_intel_mpi_runtime_cleanup_or_skip(self) -> None:
        """Launch and stop a real Intel MPI session in GridLock, asserting zero
        leftover hydra_pmi_proxy processes and zero stale /dev/shm/psm3_shm.*
        segments (or explicit skipTest when Intel MPI is absent).
        """
        intel_bin, launcher, skip_reason = discover_intel_mpi_target(REPO_ROOT)
        if intel_bin is None or launcher is None:
            rows = [
                {
                    "check": "intel_mpi_runtime_cleanup",
                    "details": skip_reason,
                    "status": "SKIP",
                }
            ]
            print("\n" + format_attach_remote_report(rows))
            self.skipTest(skip_reason)

        before_pids = _snapshot_child_pids()
        before_hydra = find_hydra_pmi_proxy_pids()
        before_shm = find_stale_psm3_shm_entries()

        with tempfile.TemporaryDirectory(prefix="gl_intel_mpi_e2e_") as td:
            root = Path(td).resolve()
            ws_dir = root / "ws"
            cfg_dir = root / "cfg"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_dir.mkdir(parents=True, exist_ok=True)
            staged_bin = ws_dir / intel_bin.name
            shutil.copy2(intel_bin, staged_bin)
            write_trust_config(cfg_dir, trusted_workspaces=[ws_dir])

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                target=staged_bin,
                extra_args=["--ranks", "2", "--config-dir", str(cfg_dir)],
                timeout=18.0,
            ) as session:
                try:
                    _assert_frame_responsive(session.frame)
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb, "Main Toolbar missing for Intel MPI session")
                    bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                    bp_edit = find_first(bp_panel, role="text", name="Function breakpoint symbol", max_depth=6)
                    bp_add = find_first(bp_panel, role="button", name="+ Add", max_depth=6)
                    self.assertIsNotNone(bp_edit, "Breakpoints symbol input missing")
                    self.assertIsNotNone(bp_add, "Breakpoints + Add button missing")
                    set_text(bp_edit, "main")
                    invoke_action(bp_add, "Press")

                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    step_over = find_first(tb, role="button", name="Step Over", max_depth=2)
                    self.assertIsNotNone(run_btn, "Main Toolbar Run button missing")
                    self.assertIsNotNone(step_over, "Main Toolbar Step Over button missing")
                    invoke_action(run_btn)
                    wait_for(
                        lambda: is_enabled(step_over) and _call_stack_non_empty(session.frame),
                        timeout=18.0,
                        interval=0.2,
                        description="Intel MPI 2-rank session paused at main",
                    )
                finally:
                    _stop_session_if_active(session.frame)
                    _close_gridlock_cleanly(session)

        deadline = time.monotonic() + 3.0
        leftover_hydra: set[int] = set()
        leftover_shm: set[str] = set()
        while True:
            leftover_hydra = find_hydra_pmi_proxy_pids() - before_hydra
            leftover_shm = find_stale_psm3_shm_entries() - before_shm
            if (not leftover_hydra and not leftover_shm) or time.monotonic() >= deadline:
                break
            time.sleep(0.15)

        leaked_children = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leftover_hydra, set(), f"Leftover hydra_pmi_proxy PIDs: {sorted(leftover_hydra)}")
        self.assertEqual(leftover_shm, set(), f"Stale /dev/shm/psm3_shm.* entries: {sorted(leftover_shm)}")
        self.assertEqual(leaked_children, [], f"Leaked child processes after Intel MPI stop: {leaked_children}")
        rows = [
            {
                "check": "intel_mpi_runtime_cleanup",
                "details": f"launched & stopped {intel_bin.name} via {Path(launcher).name}; hydra=0 psm3_shm=0",
                "status": "PASS",
            }
        ]
        print("\n" + format_attach_remote_report(rows))

    def test_05_build_output_error_click_to_jump(self) -> None:
        """Trigger compile error on disposable CMake workspace, click Build Output
        error row, verify jump to line.
        """
        if not shutil.which("cmake") or not (shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")):
            self.skipTest("cmake and C compiler are required for Build Output click-to-jump test")

        with tempfile.TemporaryDirectory(prefix="gl_build_jump_") as td:
            root = Path(td)
            ws_dir = root / "ws"
            cfg_dir = root / "cfg"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_dir.mkdir(parents=True, exist_ok=True)
            write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

            c_path, expected_line = write_broken_c_fixture(ws_dir)
            (ws_dir / "CMakeLists.txt").write_text(
                "cmake_minimum_required(VERSION 3.16)\n"
                "project(broken_e2e C)\n"
                "add_executable(broken_demo broken_demo.c)\n",
                encoding="utf-8",
            )

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                _select_bottom_build_tab(session.frame)

                # Trigger Tools -> Build Target
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                tools_menu = find_first(mb, role="menu item", name="Tools", max_depth=2) if mb else None
                build_act = (
                    find_first(tools_menu, role="menu item", name="Build Target", max_depth=4)
                    if tools_menu
                    else None
                )
                self.assertIsNotNone(build_act, "Tools -> Build Target menu item missing")
                invoke_action(build_act)

                # Wait for Build Output raw log to report the compiler error on
                # broken_demo.c:expected_line
                def _find_error_in_build_log() -> tuple[str, int] | None:
                    for tnode in find_all(session.frame, role="text", max_depth=14):
                        txt = _read_text_node(tnode, max_chars=24000)
                        if "broken_demo.c" in txt and "error:" in txt:
                            parsed = parse_build_error_line(txt, "broken_demo.c")
                            if parsed is not None:
                                return parsed
                    return None

                parsed_err = wait_for(
                    _find_error_in_build_log,
                    timeout=18.0,
                    interval=0.3,
                    description=f"Build Output error line for broken_demo.c:{expected_line}",
                )
                self.assertEqual(parsed_err, ("broken_demo.c", expected_line))

                # Locate the diagnostic row in Build Diagnostics table (Severity | File | Line | Message) and activate it
                diag_tbl = wait_for(
                    lambda: _find_table_by_header_local(session.frame, "Severity", max_depth=16),
                    timeout=6.0,
                    description="Build diagnostics table",
                )
                ti = diag_tbl.queryTable()
                target_row = -1
                for r in range(int(ti.nRows)):
                    file_cell = ti.getAccessibleAt(r, 1)
                    line_cell = ti.getAccessibleAt(r, 2)
                    fname = _safe_node_name(file_cell) if file_cell else ""
                    lnum = _safe_node_name(line_cell) if line_cell else ""
                    if "broken_demo.c" in fname and str(expected_line) in lnum:
                        target_row = r
                        break
                self.assertGreaterEqual(
                    target_row,
                    0,
                    f"Diagnostic row for broken_demo.c:{expected_line} not found in buildDiagnosticsTable",
                )

                # Double-click the diagnostic row center (emitting
                # QTableWidget::cellActivated -> jump to file:line)
                xdotool = shutil.which("xdotool")
                self.assertIsNotNone(xdotool, "xdotool required to double-click Build Output diagnostic row")
                tbl_ext = diag_tbl.queryComponent().getExtents(0)
                row_cell = ti.getAccessibleAt(target_row, 1)
                cext = row_cell.queryComponent().getExtents(0)
                cx = int(max(tbl_ext.x + 15, min(cext.x + 20, tbl_ext.x + tbl_ext.width - 10)))
                cy = int(cext.y + cext.height // 2)
                subprocess.run(
                    [xdotool, "mousemove", str(cx), str(cy), "click", "--repeat", "2", "--delay", "80", "1"],
                    check=False,
                    timeout=5,
                )

                # Assert editor opens broken_demo.c and caret jumped to
                # expected_line
                wait_for(
                    lambda: any(
                        c_path.name in _safe_node_name(t)
                        for t in find_all(session.frame, role="page tab", max_depth=10)
                    ),
                    timeout=6.0,
                    description="Editor tab 'broken_demo.c' opened after clicking Build Output error",
                )

                # Verify exact editor line number via Edit -> Go to Line...
                # (pre-filled with currentLineNumber())
                gdlg, gh = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Edit",
                    "Go to Line...",
                    title_contains="Go to Line",
                    timeout=6.0,
                )
                try:
                    spin = find_first(gdlg, role="spin button", max_depth=6)
                    self.assertIsNotNone(spin, "Go to Line dialog missing spin button")
                    jumped_line = int(round(float(spin.queryValue().currentValue)))
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(gh)
                self.assertEqual(
                    jumped_line,
                    expected_line,
                    f"Expected editor to jump to line {expected_line} after clicking Build Output error, got {jumped_line}",
                )
                _assert_frame_responsive(session.frame)

            rows = [
                {
                    "check": "build_output_error_click_to_jump",
                    "details": f"broken_demo.c:{expected_line} parsed & jumped in editor",
                    "status": "PASS",
                }
            ]
            print("\n" + format_attach_remote_report(rows))

    def test_06_launch_config_env_vars_runtime_gdb_dap_and_ctrl_f5(self) -> None:
        """Set E2E_ENV_VAR=hello_world in LaunchConfigDialog and verify runtime
        env under Ctrl+F5, GDB, and DAP.
        """
        cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("C compiler (cc/gcc/clang) required for runtime envVars probe binary")

        rows: list[dict[str, Any]] = []
        failures: list[str] = []
        before_pids = _snapshot_child_pids()

        with tempfile.TemporaryDirectory(prefix="gl_env_vars_") as td:
            root = Path(td).resolve()
            ws_dir = root / "ws"
            cfg_gdb = root / "cfg_gdb"
            cfg_dap = root / "cfg_dap"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_gdb.mkdir(parents=True, exist_ok=True)
            cfg_dap.mkdir(parents=True, exist_ok=True)
            write_trust_config(cfg_gdb, trusted_workspaces=[ws_dir.resolve()])

            out_file = root / "env_observed.txt"
            probe_src = ws_dir / "env_probe.c"
            probe_bin = ws_dir / "env_probe"
            esc_out = str(out_file).replace("\\", "\\\\").replace('"', '\\"')
            probe_src.write_text(
                "#include <stdio.h>\n"
                "#include <stdlib.h>\n"
                "int main(void) {\n"
                '    const char *v = getenv("E2E_ENV_VAR");\n'
                '    const char *s = getenv("E2E_ENV_SPACE");\n'
                '    printf("E2E_ENV_OBSERVED=%s|%s\\n", v ? v : "(null)", s ? s : "(null)");\n'
                "    fflush(stdout);\n"
                f'    FILE *f = fopen("{esc_out}", "w");\n'
                "    if (f) {\n"
                '        fprintf(f, "%s|%s\\n", v ? v : "(null)", s ? s : "(null)");\n'
                "        fclose(f);\n"
                "    }\n"
                "    return 0;\n"
                "}\n",
                encoding="utf-8",
            )
            comp = subprocess.run(
                [cc, "-g", "-O0", str(probe_src), "-o", str(probe_bin)],
                capture_output=True,
                text=True,
                shell=False,
                timeout=15,
                check=False,
            )
            self.assertEqual(comp.returncode, 0, f"Failed to compile env_probe: {comp.stderr or comp.stdout}")
            settings_toml = ws_dir / ".gridlock" / "settings.toml"

            def _wait_env_observed(
                label: str,
                *,
                frame: Any | None = None,
                root_pid: int | None = None,
                timeout: float = 15.0,
            ) -> tuple[str, set[str]]:
                observed_comms: set[str] = set()
                deadline = time.monotonic() + timeout
                last_continue = 0.0
                while time.monotonic() < deadline:
                    if root_pid:
                        for _, comm in find_descendant_process_comms(root_pid):
                            if comm:
                                observed_comms.add(comm)
                    if out_file.is_file() and out_file.stat().st_size > 0:
                        return out_file.read_text(encoding="utf-8").strip(), observed_comms
                    if frame is not None and (time.monotonic() - last_continue) >= 0.4:
                        tb_cur = find_first(frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        cont_btn = (
                            find_first(tb_cur, role="button", name="Continue", max_depth=2)
                            if tb_cur is not None
                            else None
                        )
                        if cont_btn is not None and is_enabled(cont_btn):
                            try:
                                invoke_action(cont_btn, "Press")
                                last_continue = time.monotonic()
                            except Exception:
                                # Best-effort AT-SPI2/UI probe; continue on
                                # transient error.
                                pass
                    time.sleep(0.1)
                raise TimeoutError(
                    f"Timed out after {timeout}s waiting for env_probe output file written ({label}); "
                    f"observed_comms={sorted(observed_comms)}"
                )

            # Phase 1: Configure E2E_ENV_VAR=hello_world via LaunchConfigDialog
            # UI, then verify Ctrl+F5 and GDB
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                target=probe_bin,
                extra_args=["--config-dir", str(cfg_gdb)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                _assert_frame_responsive(session.frame)

                dlg, helper = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Debug",
                    "Run / Debug Configurations...",
                    title_contains="Configurations",
                    timeout=6.0,
                )
                try:
                    edits = [n for n in find_all(dlg, role="text", max_depth=12) if _is_showing(n) and is_enabled(n)]
                    self.assertGreaterEqual(len(edits), 2, f"LaunchConfigDialog missing Name/Target edits: {len(edits)}")
                    name_edit = find_first(dlg, role="text", name_regex=r"^Name:?$", max_depth=12) or edits[0]
                    set_text(name_edit, "E2E Env Profile")
                    # Ensure Target Binary combo edit points to probe_bin
                    target_combo = find_first(dlg, role="combo box", max_depth=10)
                    target_edit = (
                        find_first(target_combo, role="text", max_depth=4) if target_combo is not None else None
                    ) or edits[1]
                    set_text(target_edit, str(probe_bin))

                    # Click "Paste KEY=VALUE..." (accessible name "Paste
                    # Environment Variables") via EnvVarsEditorWidget
                    paste_btn = (
                        find_first(dlg, role="button", name="Paste Environment Variables", max_depth=18)
                        or find_first(dlg, role="button", name="Paste KEY=VALUE...", max_depth=18)
                    )
                    self.assertIsNotNone(paste_btn, "LaunchConfigDialog missing Paste Environment Variables button")
                    paste_btn_name = _safe_node_name(paste_btn) or "Paste Environment Variables"
                    paste_helper = _click_button_async(session.pid, paste_btn_name)
                    try:
                        paste_dlg = wait_for(
                            lambda: next(
                                (
                                    d
                                    for d in _find_visible_dialogs(session.app, session.frame)
                                    if d != dlg
                                    and (
                                        "paste environment" in _safe_node_name(d).lower()
                                        or find_first(d, role="text", max_depth=6) is not None
                                    )
                                ),
                                None,
                            ),
                            timeout=6.0,
                            interval=0.1,
                            description="Paste Environment Variables dialog",
                        )
                        paste_edit = find_first(paste_dlg, role="text", max_depth=6)
                        self.assertIsNotNone(paste_edit, "Paste Environment Variables dialog missing text edit")
                        set_text(paste_edit, "E2E_ENV_VAR=hello_world\nE2E_ENV_SPACE=hello world")
                        paste_ok = find_first(paste_dlg, role="button", name="OK", max_depth=6)
                        self.assertIsNotNone(paste_ok, "Paste Environment Variables dialog missing OK button")
                        invoke_action(paste_ok, "Press")
                        wait_for(
                            lambda: not any(
                                d != dlg and "paste environment" in _safe_node_name(d).lower()
                                for d in _find_visible_dialogs(session.app, session.frame)
                            ),
                            timeout=5.0,
                            interval=0.1,
                            description="Paste Environment Variables dialog closed",
                        )
                    finally:
                        _finish_helper(paste_helper)

                    ok_btn = (
                        find_first(dlg, role="button", name="Save and close Run and Debug Configurations", max_depth=10)
                        or find_first(dlg, role="button", name="OK", max_depth=10)
                        or find_first(dlg, role="button", name="Save", max_depth=10)
                    )
                    self.assertIsNotNone(ok_btn, "LaunchConfigDialog missing OK button")
                    invoke_action(ok_btn, "Press")
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)

                wait_for(
                    lambda: verify_launch_config_toml(
                        settings_toml,
                        "E2E Env Profile",
                        expected_env={
                            "E2E_ENV_VAR": "hello_world",
                            "E2E_ENV_SPACE": "hello world",
                        },
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description=".gridlock/settings.toml persisting E2E_ENV_VAR and E2E_ENV_SPACE",
                )
                rows.append(
                    {
                        "check": "launch_config_env_persisted",
                        "details": "E2E_ENV_VAR + E2E_ENV_SPACE saved via LaunchConfigDialog",
                        "status": "PASS",
                    }
                )

                expected_observed = "hello_world|hello world"

                # 1. Ctrl+F5 / Debug -> Run without Debugger
                if out_file.exists():
                    out_file.unlink()
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                dbg_menu = find_first(mb, role="menu item", name="Debug", max_depth=2) if mb else None
                run_no_dbg = (
                    find_first(dbg_menu, role="menu item", name="Run without Debugger", max_depth=4)
                    if dbg_menu
                    else None
                )
                self.assertIsNotNone(run_no_dbg, "Debug -> Run without Debugger menu item missing")
                invoke_action(run_no_dbg)
                ctrl_f5_val, _ = _wait_env_observed("Ctrl+F5")
                if ctrl_f5_val == expected_observed:
                    rows.append({"check": "env_runtime_ctrl_f5", "details": f"observed={ctrl_f5_val!r}", "status": "PASS"})
                else:
                    rows.append({"check": "env_runtime_ctrl_f5", "details": f"observed={ctrl_f5_val!r}", "status": "FAIL"})
                    failures.append(
                        f"Ctrl+F5 (Run without Debugger): expected {expected_observed!r}, got {ctrl_f5_val!r}"
                    )

                # 2. GDB backend launch (auto-Continue past stopAtMainOnLaunch
                # if paused)
                if out_file.exists():
                    out_file.unlink()
                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb, "Main Toolbar missing for GDB env launch")
                spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                if spin is not None:
                    set_spin_value(spin, 1)
                run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                self.assertIsNotNone(run_btn, "Main Toolbar Run button missing")
                try:
                    invoke_action(run_btn, "Press")
                    gdb_val, gdb_comms = _wait_env_observed("GDB", frame=session.frame, root_pid=session.pid)
                finally:
                    _stop_session_if_active(session.frame)
                if gdb_val == expected_observed:
                    rows.append(
                        {
                            "check": "env_runtime_gdb",
                            "details": f"observed={gdb_val!r} comms={sorted(gdb_comms)}",
                            "status": "PASS",
                        }
                    )
                else:
                    rows.append(
                        {
                            "check": "env_runtime_gdb",
                            "details": f"observed={gdb_val!r} comms={sorted(gdb_comms)}",
                            "status": "FAIL",
                        }
                    )
                    failures.append(f"GDB launch: expected {expected_observed!r}, got {gdb_val!r}")
                _close_gridlock_cleanly(session)

            # Phase 2: DAP (lldb-dap) launch using the exact same
            # LaunchConfigDialog-persisted .gridlock/settings.toml
            dap_bin = shutil.which("lldb-dap") or shutil.which("lldb-vscode")
            if not dap_bin:
                rows.append({"check": "env_runtime_dap", "details": "lldb-dap not installed on host", "status": "SKIP"})
            else:
                written_dap = write_backend_config(cfg_dap, "lldb-dap")
                esc_ws = str(ws_dir.resolve()).replace("\\", "\\\\").replace('"', '\\"')
                dap_cfg_toml = written_dap["config_toml"]
                dap_cfg_toml.write_text(
                    dap_cfg_toml.read_text(encoding="utf-8")
                    + f'\n[plugins]\ntrusted_workspaces = ["{esc_ws}"]\n',
                    encoding="utf-8",
                )
                if out_file.exists():
                    out_file.unlink()
                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    target=probe_bin,
                    extra_args=["--config-dir", str(cfg_dap)],
                    timeout=15.0,
                ) as dap_sess:
                    assert dap_sess.pid is not None
                    _assert_frame_responsive(dap_sess.frame)
                    tb_d = find_first(dap_sess.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb_d, "Main Toolbar missing for DAP env launch")
                    spin_d = find_first(tb_d, role="spin button", name="MPI Rank Count", max_depth=2)
                    if spin_d is not None:
                        set_spin_value(spin_d, 1)
                    run_d = find_first(tb_d, role="button", name="Run", max_depth=2)
                    self.assertIsNotNone(run_d, "Main Toolbar Run button missing for DAP")
                    try:
                        invoke_action(run_d, "Press")
                        dap_val, dap_comms = _wait_env_observed("DAP", frame=dap_sess.frame, root_pid=dap_sess.pid)
                        for _, comm in find_descendant_process_comms(dap_sess.pid):
                            if comm:
                                dap_comms.add(comm)
                    finally:
                        _stop_session_if_active(dap_sess.frame)
                    _close_gridlock_cleanly(dap_sess)
                used_dap = any(c in ("lldb-dap", "lldb-vscode") for c in dap_comms)
                used_gdb = any(c == "gdb" or c.startswith("gdb") for c in dap_comms)
                if dap_val == expected_observed and used_dap and not used_gdb:
                    rows.append(
                        {
                            "check": "env_runtime_dap",
                            "details": f"observed={dap_val!r} comms={sorted(dap_comms)}",
                            "status": "PASS",
                        }
                    )
                else:
                    rows.append(
                        {
                            "check": "env_runtime_dap",
                            "details": f"observed={dap_val!r} comms={sorted(dap_comms)} dap_seen={used_dap}",
                            "status": "FAIL",
                        }
                    )
                    if used_gdb or not used_dap:
                        failures.append(
                            f"DAP launch did not verify lldb-dap process (dap_seen={used_dap}, comms={sorted(dap_comms)})"
                        )
                    if dap_val != expected_observed:
                        failures.append(f"DAP (lldb-dap) launch: expected {expected_observed!r}, got {dap_val!r}")

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after envVars launch checks: {leaked}")
        print("\n" + format_attach_remote_report(rows))
        self.assertEqual(failures, [], "LaunchConfigDialog envVars runtime propagation failed:\n  - " + "\n  - ".join(failures))
