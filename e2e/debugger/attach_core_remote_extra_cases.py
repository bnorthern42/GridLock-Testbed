"""Additional live test case mixin for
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
from e2e.debugger.attach_core_remote_helpers import (  # noqa: E402
    _click_remote_tab_button_async,
    _close_gridlock_cleanly,
    _collect_dock_texts,
    _is_showing,
    _terminate_child_cleanly,
    allocate_ephemeral_loopback_port,
    check_gdbserver_available,
    check_ptrace_allowed,
    format_attach_remote_report,
    read_host_ptrace_scope,
    read_proc_tracer_pid,
    validate_remote_toml_roundtrip,
    verify_launch_config_toml,
    write_attach_helper_c,
)
from e2e.debugger.test_gui_backend_and_matrix import (  # noqa: E402
    find_descendant_process_comms,
    write_backend_config,
)
from e2e.debugger.test_gui_debugger_edge_cases import (  # noqa: E402
    _wait_for_stopped,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _add_function_breakpoint,
    _stop_session_if_active,
)
from e2e.profiler.test_gui_caliper_reports import (  # noqa: E402
    _click_button_async,
    _complete_open_file_dialog,
    _complete_save_file_dialog,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
)
from e2e.vcs.test_gui_git_vcs import _read_text_node  # noqa: E402


class AttachCoreRemoteExtraCasesMixin:
    """Additional live test cases mixed into AttachCoreAndRemoteLiveTests."""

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

            out_file = root / "env_observed.txt"
            probe_src = ws_dir / "env_probe.c"
            probe_bin = ws_dir / "env_probe"
            esc_out = str(out_file).replace("\\", "\\\\").replace('"', '\\"')
            probe_src.write_text(
                "#include <stdio.h>\n"
                "#include <stdlib.h>\n"
                "int main(void) {\n"
                '    const char *v = getenv("E2E_ENV_VAR");\n'
                '    printf("E2E_ENV_OBSERVED=%s\\n", v ? v : "(null)");\n'
                "    fflush(stdout);\n"
                f'    FILE *f = fopen("{esc_out}", "w");\n'
                "    if (f) {\n"
                '        fprintf(f, "%s\\n", v ? v : "(null)");\n'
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

                    # Click "Paste KEY=VALUE..." to enter
                    # E2E_ENV_VAR=hello_world via EnvVarsEditorWidget
                    paste_btn = find_first(dlg, role="button", name="Paste KEY=VALUE...", max_depth=14)
                    self.assertIsNotNone(paste_btn, "LaunchConfigDialog missing 'Paste KEY=VALUE...' button")
                    paste_helper = _click_button_async(session.pid, "Paste KEY=VALUE...")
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
                        set_text(paste_edit, "E2E_ENV_VAR=hello_world")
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

                    ok_btn = find_first(dlg, role="button", name="OK", max_depth=8) or find_first(
                        dlg, role="button", name="Save", max_depth=8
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
                        expected_env={"E2E_ENV_VAR": "hello_world"},
                    ),
                    timeout=5.0,
                    interval=0.1,
                    description=".gridlock/settings.toml persisting E2E_ENV_VAR=hello_world",
                )
                rows.append(
                    {
                        "check": "launch_config_env_persisted",
                        "details": "E2E_ENV_VAR=hello_world saved via LaunchConfigDialog",
                        "status": "PASS",
                    }
                )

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
                if ctrl_f5_val == "hello_world":
                    rows.append({"check": "env_runtime_ctrl_f5", "details": f"observed={ctrl_f5_val!r}", "status": "PASS"})
                else:
                    rows.append({"check": "env_runtime_ctrl_f5", "details": f"observed={ctrl_f5_val!r}", "status": "FAIL"})
                    failures.append(f"Ctrl+F5 (Run without Debugger): expected 'hello_world', got {ctrl_f5_val!r}")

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
                if gdb_val == "hello_world":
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
                    failures.append(f"GDB launch: expected 'hello_world', got {gdb_val!r}")
                _close_gridlock_cleanly(session)

            # Phase 2: DAP (lldb-dap) launch using the exact same
            # LaunchConfigDialog-persisted .gridlock/settings.toml
            dap_bin = shutil.which("lldb-dap") or shutil.which("lldb-vscode")
            if not dap_bin:
                rows.append({"check": "env_runtime_dap", "details": "lldb-dap not installed on host", "status": "SKIP"})
            else:
                write_backend_config(cfg_dap, "lldb-dap")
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
                if dap_val == "hello_world" and used_dap and not used_gdb:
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
                    if dap_val != "hello_world":
                        failures.append(f"DAP (lldb-dap) launch: expected 'hello_world', got {dap_val!r}")

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after envVars launch checks: {leaked}")
        print("\n" + format_attach_remote_report(rows))
        self.assertEqual(failures, [], "LaunchConfigDialog envVars runtime propagation failed:\n  - " + "\n  - ".join(failures))

    def test_07_live_attach_and_detach_process(self) -> None:
        """When ptrace_scope == 0, attach to a live child helper, verify Call
        Stack & Registers, and detach cleanly.
        """
        scope_raw = read_host_ptrace_scope()
        ptrace_ok, ptrace_reason = check_ptrace_allowed(scope_raw)
        if not ptrace_ok:
            self.skipTest(f"Live ptrace attach skipped ({ptrace_reason})")

        before_pids = _snapshot_child_pids()
        helper_proc: subprocess.Popen[str] | None = None
        rows: list[dict[str, Any]] = []

        try:
            with tempfile.TemporaryDirectory(prefix="gl_live_attach_") as td:
                root = Path(td).resolve()
                ws_dir = root / "ws"
                cfg_dir = root / "cfg"
                ws_dir.mkdir(parents=True, exist_ok=True)
                cfg_dir.mkdir(parents=True, exist_ok=True)

                cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
                if cc:
                    src = write_attach_helper_c(ws_dir)
                    helper_bin = ws_dir / "attach_sleep_helper"
                    comp = subprocess.run(
                        [cc, "-g", "-O0", str(src), "-o", str(helper_bin)],
                        capture_output=True,
                        text=True,
                        shell=False,
                        timeout=15,
                        check=False,
                    )
                    self.assertEqual(comp.returncode, 0, f"Failed compiling attach helper: {comp.stderr}")
                    helper_cmd = [str(helper_bin)]
                else:
                    (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
                    helper_cmd = ["sleep", "90"]

                helper_proc = subprocess.Popen(
                    helper_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    shell=False,
                )
                helper_pid = int(helper_proc.pid)
                helper_pid_str = str(helper_pid)
                time.sleep(0.2)
                self.assertIsNone(helper_proc.poll(), "Attach helper exited prematurely")

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    dlg, dlg_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Debug",
                        "Attach to Process...",
                        title_contains="Attach",
                        timeout=6.0,
                    )
                    dlg_children = _safe_children(dlg)
                    btn_panel = dlg_children[-1] if dlg_children else dlg
                    dialog_closed = False
                    try:
                        layered = wait_for(
                            lambda: find_first(dlg, role="layered pane", max_depth=3),
                            timeout=5.0,
                            description="AttachProcessDialog tab layered pane",
                        )
                        pages = _safe_children(layered)
                        self.assertGreaterEqual(len(pages), 2, "AttachProcessDialog missing Local/Remote tab pages")
                        local_page = pages[0]
                        local_children = _safe_children(local_page)
                        filter_edit = next((c for c in local_children if _safe_node_role(c) == "text"), None)
                        wait_for(
                            lambda: find_first(local_page, name="Refresh", max_depth=2),
                            timeout=6.0,
                            interval=0.15,
                            description="Attach dialog Refresh button after /proc scan",
                        )
                        proc_tree = next((c for c in local_children if _safe_node_role(c) in ("tree", "tree table")), None)
                        self.assertIsNotNone(filter_edit, "Attach dialog missing Filter edit")
                        self.assertIsNotNone(proc_tree, "Attach dialog missing process tree")

                        set_text(filter_edit, helper_pid_str)
                        time.sleep(0.3)

                        def _find_pid_cell() -> Any | None:
                            try:
                                count = int(getattr(proc_tree, "childCount", 0))
                                if count <= 4 or count > 80:
                                    return None
                                for idx in range(min(count, 40)):
                                    ch = proc_tree[idx]
                                    if _safe_node_role(ch) == "table cell" and helper_pid_str in _safe_node_name(ch):
                                        return ch
                            except Exception:
                                # Best-effort AT-SPI2/UI probe; continue on
                                # transient error.
                                pass
                            return None

                        pid_cell = wait_for(
                            _find_pid_cell,
                            timeout=8.0,
                            interval=0.2,
                            description=f"helper PID {helper_pid_str} in filtered AttachProcessDialog tree",
                        )

                        # Select the filtered row so 'Attach to Selected' (in
                        # bounded dlg[-1]) enables.
                        attach_btn = find_first(btn_panel, name="Attach to Selected", max_depth=2)
                        self.assertIsNotNone(attach_btn, "Attach dialog missing 'Attach to Selected' button in dlg[-1]")
                        try:
                            invoke_action(pid_cell)
                        except Exception:
                            # Best-effort AT-SPI2/UI probe; continue on
                            # transient error.
                            pass
                        if not is_enabled(attach_btn):
                            try:
                                proc_tree.queryComponent().grabFocus()
                            except Exception:
                                # Best-effort AT-SPI2/UI probe; continue on
                                # transient error.
                                pass
                            xdotool = shutil.which("xdotool")
                            if xdotool:
                                subprocess.run(
                                    [xdotool, "key", "--delay", "40", "Home", "Down", "Up"],
                                    shell=False,
                                    check=False,
                                    timeout=4.0,
                                )
                            if not is_enabled(attach_btn):
                                try:
                                    ti = proc_tree.queryTable()
                                    if int(ti.nRows) > 0:
                                        ti.addRowSelection(0)
                                except Exception:
                                    # Best-effort AT-SPI2/UI probe; continue on
                                    # transient error.
                                    pass
                        wait_for(
                            lambda: is_enabled(attach_btn),
                            timeout=5.0,
                            interval=0.1,
                            description="'Attach to Selected' button enabled after selecting helper PID",
                        )
                        invoke_action(attach_btn, "Press")
                        dialog_closed = True
                    finally:
                        if not dialog_closed:
                            try:
                                cb = find_first(btn_panel, name="Cancel", max_depth=2)
                                if cb is not None:
                                    invoke_action(cb)
                            except Exception:
                                # Best-effort AT-SPI2/UI probe; continue on
                                # transient error.
                                pass
                        _finish_helper(dlg_helper)

                    try:
                        # Confirm GDB attached to our live helper PID and
                        # paused it
                        _wait_for_stopped(session.frame, timeout=16.0)
                        tracer_while_attached = wait_for(
                            lambda: t if (t := read_proc_tracer_pid(helper_pid)) and t > 0 else None,
                            timeout=8.0,
                            interval=0.15,
                            description=f"TracerPid > 0 on attached helper PID {helper_pid}",
                        )
                        rows.append(
                            {
                                "check": "live_attach_tracer_pid",
                                "details": f"helper PID {helper_pid} traced by PID {tracer_while_attached} ({ptrace_reason})",
                                "status": "PASS",
                            }
                        )

                        # Verify Call Stack dock populates frames (sleep /
                        # nanosleep / attach_helper_wait_loop / 0x...)
                        def _call_stack_ready() -> list[str] | None:
                            txts = _collect_dock_texts(session.frame, "Call Stack")
                            if any(
                                k in t.lower()
                                for t in txts
                                for k in ("attach_helper", "main", "sleep", "0x")
                            ):
                                return txts
                            return None

                        cs_texts = wait_for(
                            _call_stack_ready,
                            timeout=12.0,
                            interval=0.25,
                            description="Call Stack dock populated with attached process frames",
                        )
                        rows.append(
                            {
                                "check": "live_attach_call_stack",
                                "details": f"{len(cs_texts)} entries (sample: {cs_texts[:3]})",
                                "status": "PASS",
                            }
                        )

                        # Verify Registers dock populates live CPU registers
                        # (rip / rsp / rax / 0x...)
                        def _registers_ready() -> list[str] | None:
                            txts = _collect_dock_texts(session.frame, "Registers")
                            if any(
                                k in t.lower()
                                for t in txts
                                for k in ("rip", "rsp", "pc", "0x")
                            ):
                                return txts
                            return None

                        reg_texts = wait_for(
                            _registers_ready,
                            timeout=12.0,
                            interval=0.25,
                            description="Registers dock populated with attached process registers",
                        )
                        rows.append(
                            {
                                "check": "live_attach_registers",
                                "details": f"{len(reg_texts)} entries (sample: {reg_texts[:4]})",
                                "status": "PASS",
                            }
                        )
                    finally:
                        # Detach cleanly via Stop (-target-detach for attached
                        # targets)
                        _stop_session_if_active(session.frame)

                    # Assert helper process detached cleanly (TracerPid == 0)
                    # and stayed ALIVE!
                    wait_for(
                        lambda: read_proc_tracer_pid(helper_pid) == 0,
                        timeout=8.0,
                        interval=0.15,
                        description=f"helper PID {helper_pid} detached cleanly (TracerPid == 0)",
                    )
                    self.assertIsNone(
                        helper_proc.poll(),
                        "Detaching from attached process killed the target instead of detaching cleanly!",
                    )
                    rows.append(
                        {
                            "check": "live_detach_preserves_target",
                            "details": f"PID {helper_pid} TracerPid=0 and still running",
                            "status": "PASS",
                        }
                    )
                    _assert_frame_responsive(session.frame)
                    _close_gridlock_cleanly(session)
        finally:
            _terminate_child_cleanly(helper_proc)

        self.assertIsNotNone(helper_proc)
        self.assertIsNotNone(helper_proc.poll(), "Attach helper process must be reaped in finally")
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after live attach/detach: {leaked}")
        print("\n" + format_attach_remote_report(rows))

    def test_08_remote_toml_roundtrip_and_loopback_gdbserver(self) -> None:
        """Verify EXPORT/IMPORT REMOTE.TOML round-trip in temp dir and live
        127.0.0.1 gdbserver connect when installed.
        """
        demo_src_bin = REPO_ROOT / "build" / "bin" / "c17_demo"
        if not demo_src_bin.is_file():
            self.skipTest(f"c17_demo binary missing: {demo_src_bin}")

        before_pids = _snapshot_child_pids()
        gdbserver_proc: subprocess.Popen[str] | None = None
        rows: list[dict[str, Any]] = []
        gdbserver_ok, gdbserver_info = check_gdbserver_available()

        try:
            with tempfile.TemporaryDirectory(prefix="gl_remote_gdbserver_") as td:
                root = Path(td).resolve()
                ws_dir = root / "ws"
                cfg_dir = root / "cfg"
                ws_dir.mkdir(parents=True, exist_ok=True)
                cfg_dir.mkdir(parents=True, exist_ok=True)
                demo_copy = ws_dir / "c17_demo"
                shutil.copy2(demo_src_bin, demo_copy)
                exported_toml = root / "exported_remote.toml"
                port = allocate_ephemeral_loopback_port()
                loopback_ep = f"127.0.0.1:{port}"

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    target=demo_copy,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    if gdbserver_ok:
                        _add_function_breakpoint(session.frame, "main")
                        gdbserver_proc = subprocess.Popen(
                            [gdbserver_info, loopback_ep, str(demo_copy)],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            text=True,
                            shell=False,
                        )
                        time.sleep(0.5)
                        self.assertIsNone(
                            gdbserver_proc.poll(),
                            f"gdbserver exited early on {loopback_ep}",
                        )

                    dlg, dlg_helper = _open_menu_dialog(
                        session.app,
                        session.frame,
                        session.pid,
                        "Debug",
                        "Attach to Process...",
                        title_contains="Attach",
                        timeout=6.0,
                    )
                    dlg_children = _safe_children(dlg)
                    btn_panel = dlg_children[-1] if dlg_children else dlg
                    dialog_closed = False
                    try:
                        tab_list = find_first(dlg, role="page tab list", max_depth=3)
                        remote_tab = (
                            find_first(tab_list, role="page tab", name_regex=r"Remote\s+Target", max_depth=2)
                            if tab_list
                            else None
                        )
                        self.assertIsNotNone(remote_tab, "Attach dialog missing Remote Target tab")
                        invoke_action(remote_tab, "Press")
                        time.sleep(0.25)

                        layered = find_first(dlg, role="layered pane", max_depth=3)
                        pages = _safe_children(layered) if layered is not None else []
                        self.assertGreaterEqual(len(pages), 2)
                        remote_page = pages[1]
                        remote_children = _safe_children(remote_page)

                        endpoint_edit = next(
                            (
                                c
                                for c in remote_children
                                if _safe_node_role(c) == "text" and "Endpoint" in _safe_node_name(c)
                            ),
                            None,
                        )
                        sym_edit = next(
                            (
                                c
                                for c in remote_children
                                if _safe_node_role(c) == "text"
                                and ("Symbol" in _safe_node_name(c) or c != endpoint_edit)
                            ),
                            None,
                        )
                        self.assertIsNotNone(endpoint_edit, "Remote Target missing Endpoint(s) edit")
                        set_text(endpoint_edit, loopback_ep)
                        if sym_edit is not None:
                            set_text(sym_edit, str(demo_copy))

                        # 1. Exercise EXPORT... -> verify exported_remote.toml
                        # on disk
                        exp_helper = _click_remote_tab_button_async(session.pid, "EXPORT")
                        try:
                            save_dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if d != dlg
                                        and (
                                            "export" in _safe_node_name(d).lower()
                                            or find_first(d, role="button", name="Save", max_depth=8) is not None
                                        )
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description="Export remote.toml Save dialog",
                            )
                            _complete_save_file_dialog(session, exported_toml, save_dlg)
                        finally:
                            _finish_helper(exp_helper)

                        wait_for(
                            lambda: exported_toml.is_file() and exported_toml.stat().st_size > 0,
                            timeout=5.0,
                            interval=0.1,
                            description="exported_remote.toml written to disk",
                        )
                        rt_ok, rt_msg = validate_remote_toml_roundtrip(
                            exported_toml,
                            expected_endpoint=loopback_ep,
                            expected_symbol_binary=str(demo_copy) if sym_edit is not None else None,
                        )
                        self.assertTrue(rt_ok, f"Exported remote.toml validation failed: {rt_msg}")
                        rows.append(
                            {
                                "check": "remote_toml_export",
                                "details": f"exported {loopback_ep} to {exported_toml.name}",
                                "status": "PASS",
                            }
                        )

                        # 2. Mutate endpoint in UI to a different port, then
                        # IMPORT REMOTE.TOML... -> verify restoration
                        set_text(endpoint_edit, "127.0.0.1:9999")
                        self.assertEqual(_read_text_node(endpoint_edit, 256).strip(), "127.0.0.1:9999")

                        imp_helper = _click_remote_tab_button_async(session.pid, "IMPORT REMOTE.TOML")
                        try:
                            open_dlg = wait_for(
                                lambda: next(
                                    (
                                        d
                                        for d in _find_visible_dialogs(session.app, session.frame)
                                        if d != dlg
                                        and (
                                            "import" in _safe_node_name(d).lower()
                                            or find_first(d, role="button", name="Open", max_depth=8) is not None
                                        )
                                    ),
                                    None,
                                ),
                                timeout=6.0,
                                interval=0.1,
                                description="Import remote.toml Open dialog",
                            )
                            _complete_open_file_dialog(session, exported_toml, open_dlg)
                        finally:
                            _finish_helper(imp_helper)

                        wait_for(
                            lambda: _read_text_node(endpoint_edit, 256).strip() == loopback_ep,
                            timeout=5.0,
                            interval=0.1,
                            description=f"IMPORT REMOTE.TOML restored Endpoint(s) to {loopback_ep}",
                        )
                        rows.append(
                            {
                                "check": "remote_toml_import",
                                "details": f"restored {loopback_ep} from {exported_toml.name}",
                                "status": "PASS",
                            }
                        )

                        if gdbserver_ok:
                            connect_btn = find_first(btn_panel, name="Connect Remote Target", max_depth=2)
                            self.assertIsNotNone(connect_btn, "Attach dialog missing 'Connect Remote Target' in dlg[-1]")
                            self.assertTrue(is_enabled(connect_btn), "'Connect Remote Target' unexpectedly disabled")
                            invoke_action(connect_btn, "Press")
                            dialog_closed = True
                        else:
                            cancel_btn = find_first(btn_panel, name="Cancel", max_depth=2)
                            self.assertIsNotNone(cancel_btn)
                            invoke_action(cancel_btn)
                            dialog_closed = True
                            time.sleep(0.2)
                    finally:
                        if not dialog_closed:
                            try:
                                cb = find_first(btn_panel, name="Cancel", max_depth=2)
                                if cb is not None:
                                    invoke_action(cb)
                            except Exception:
                                # Best-effort AT-SPI2/UI probe; continue on
                                # transient error.
                                pass
                        _finish_helper(dlg_helper)

                    if not gdbserver_ok:
                        _assert_frame_responsive(session.frame)
                        _close_gridlock_cleanly(session)
                        rows.append(
                            {
                                "check": "loopback_gdbserver_connect",
                                "details": gdbserver_info,
                                "status": "SKIP",
                            }
                        )
                        print("\n" + format_attach_remote_report(rows))
                        self.skipTest(f"EXPORT/IMPORT REMOTE.TOML verified; live loopback gdbserver skipped ({gdbserver_info})")

                    # Live loopback gdbserver verification: hit main, inspect
                    # Registers, stop cleanly
                    try:
                        _wait_for_stopped(session.frame, timeout=16.0)
                        tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                        cont_btn = find_first(tb, role="button", name="Continue", max_depth=2) if tb else None
                        if cont_btn is not None and is_enabled(cont_btn):
                            invoke_action(cont_btn, "Press")
                            _wait_for_stopped(session.frame, timeout=14.0)

                        def _remote_registers_ready() -> list[str] | None:
                            txts = _collect_dock_texts(session.frame, "Registers")
                            if any(
                                k in t.lower()
                                for t in txts
                                for k in ("rip", "rsp", "pc", "0x")
                            ):
                                return txts
                            return None

                        reg_texts = wait_for(
                            _remote_registers_ready,
                            timeout=12.0,
                            interval=0.25,
                            description="Registers dock populated from loopback gdbserver session",
                        )
                        rows.append(
                            {
                                "check": "loopback_gdbserver_connect",
                                "details": f"connected {loopback_ep}, registers={len(reg_texts)}",
                                "status": "PASS",
                            }
                        )
                    finally:
                        _stop_session_if_active(session.frame)
                    _close_gridlock_cleanly(session)
        finally:
            _terminate_child_cleanly(gdbserver_proc)

        if gdbserver_proc is not None:
            self.assertIsNotNone(gdbserver_proc.poll(), "gdbserver process must be reaped in finally")
        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after remote gdbserver test: {leaked}")
        print("\n" + format_attach_remote_report(rows))
