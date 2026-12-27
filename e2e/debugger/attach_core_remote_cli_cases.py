"""CLI --attach, --remote, and --core launch workflow tests (T-043 / ef9d48c7)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from e2e.common.pyatspi_harness import (
    GridLockSession,
    find_all,
    find_first,
    is_enabled,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (
    _assert_frame_responsive,
    _snapshot_child_pids,
    detect_child_orphans,
)
from e2e.debugger.attach_core_remote_helpers import (
    _close_gridlock_cleanly,
    allocate_ephemeral_loopback_port,
    check_gdbserver_available,
    check_ptrace_allowed,
    format_attach_remote_report,
    parse_proc_tracer_pid,
    read_host_ptrace_scope,
    write_attach_helper_c,
)
from e2e.debugger.test_gui_backend_and_matrix import (
    _call_stack_non_empty,
    _count_register_hex_cells,
)
from e2e.debugger.test_gui_hpc_execution import _stop_session_if_active
from e2e.plugins.test_gui_workspace_trust import write_trust_config
from e2e.pyatspi_smoke import _safe_node_name

REPO_ROOT = Path(__file__).resolve().parents[2]


def _compile_attach_helper(ws_dir: Path) -> Path:
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        raise RuntimeError("C compiler (cc/gcc/clang) required for CLI attach/core fixture")
    src = write_attach_helper_c(ws_dir)
    out_bin = ws_dir / "cli_attach_helper"
    proc = subprocess.run(
        [cc, "-g", "-O0", str(src), "-o", str(out_bin)],
        capture_output=True,
        text=True,
        shell=False,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0 or not out_bin.is_file():
        raise RuntimeError(f"Failed to compile attach helper: {proc.stderr or proc.stdout}")
    return out_bin


def _terminate_proc(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3.0)
    except Exception:  # Best-effort force kill on stubborn child process.
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except Exception:
            pass


class AttachCoreRemoteCliCasesMixin:
    """CLI --attach, --remote, and --core launch workflow tests."""

    def test_08_cli_attach_pid_workflow(self) -> None:
        """Launch GridLock with --attach <pid>, assert live attach, detach cleanly,
        and leave zero orphan helper/gdb PIDs.
        """
        ptrace_ok, ptrace_reason = check_ptrace_allowed(read_host_ptrace_scope())
        if not ptrace_ok:
            self.skipTest(f"Skipping --attach <pid>: {ptrace_reason}")

        before_pids = _snapshot_child_pids()
        helper_proc: subprocess.Popen[str] | None = None
        try:
            with tempfile.TemporaryDirectory(prefix="gl_cli_attach_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir(parents=True, exist_ok=True)
                cfg.mkdir(parents=True, exist_ok=True)
                write_trust_config(cfg, trusted_workspaces=[ws])
                helper_bin = _compile_attach_helper(ws)

                helper_proc = subprocess.Popen(
                    [str(helper_bin)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    shell=False,
                )
                time.sleep(0.25)
                self.assertIsNone(helper_proc.poll(), "attach helper exited prematurely")

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg), "--attach", str(helper_proc.pid)],
                    timeout=18.0,
                ) as session:
                    try:
                        _assert_frame_responsive(session.frame)

                        def _attached_state() -> bool:
                            if _call_stack_non_empty(session.frame):
                                return True
                            if _count_register_hex_cells(session.frame) > 0:
                                return True
                            status_p = Path(f"/proc/{helper_proc.pid}/status")
                            if status_p.is_file():
                                tpid = parse_proc_tracer_pid(status_p.read_text(encoding="utf-8", errors="replace"))
                                if tpid and tpid > 0:
                                    return True
                            return False

                        wait_for(
                            _attached_state,
                            timeout=14.0,
                            interval=0.2,
                            description=f"GridLock --attach {helper_proc.pid} live debugger attach",
                        )
                    finally:
                        _stop_session_if_active(session.frame)
                        _close_gridlock_cleanly(session)
        finally:
            _terminate_proc(helper_proc)

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after --attach: {leaked}")
        rows = [{"check": "cli:--attach", "details": "attached live PID, detached, 0 orphans", "status": "PASS"}]
        print("\n" + format_attach_remote_report(rows))

    def test_09_cli_remote_loopback_workflow(self) -> None:
        """Launch GridLock with --remote 127.0.0.1:<port> against local gdbserver
        (or explicitly skipTest when gdbserver is absent).
        """
        gs_ok, gs_info = check_gdbserver_available()
        if not gs_ok:
            rows = [{"check": "cli:--remote", "details": gs_info, "status": "SKIP"}]
            print("\n" + format_attach_remote_report(rows))
            self.skipTest(f"Skipping --remote 127.0.0.1:<port>: {gs_info}")

        before_pids = _snapshot_child_pids()
        gs_proc: subprocess.Popen[str] | None = None
        try:
            with tempfile.TemporaryDirectory(prefix="gl_cli_remote_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir(parents=True, exist_ok=True)
                cfg.mkdir(parents=True, exist_ok=True)
                write_trust_config(cfg, trusted_workspaces=[ws])
                target_bin = _compile_attach_helper(ws)
                port = allocate_ephemeral_loopback_port()

                gs_proc = subprocess.Popen(
                    [gs_info, f"127.0.0.1:{port}", str(target_bin)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    shell=False,
                )
                time.sleep(0.35)
                self.assertIsNone(gs_proc.poll(), "gdbserver exited prematurely")

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    target=target_bin,
                    extra_args=["--config-dir", str(cfg), "--remote", f"127.0.0.1:{port}"],
                    timeout=18.0,
                ) as session:
                    try:
                        _assert_frame_responsive(session.frame)
                        wait_for(
                            lambda: _count_register_hex_cells(session.frame) > 0
                            or _call_stack_non_empty(session.frame),
                            timeout=14.0,
                            interval=0.2,
                            description=f"GridLock --remote 127.0.0.1:{port} populated registers/stack",
                        )
                    finally:
                        _stop_session_if_active(session.frame)
                        _close_gridlock_cleanly(session)
        finally:
            _terminate_proc(gs_proc)

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after --remote: {leaked}")
        rows = [{"check": "cli:--remote", "details": "connected loopback gdbserver, 0 orphans", "status": "PASS"}]
        print("\n" + format_attach_remote_report(rows))

    def test_10_cli_core_dump_workflow(self) -> None:
        """Launch GridLock with --core <tmp_core> (using real gcore ELF core when
        available), verify post-mortem load without crash, and leave 0 orphans.
        """
        before_pids = _snapshot_child_pids()
        helper_proc: subprocess.Popen[str] | None = None
        real_core = False
        try:
            with tempfile.TemporaryDirectory(prefix="gl_cli_core_") as td:
                root = Path(td).resolve()
                ws = root / "ws"
                cfg = root / "cfg"
                ws.mkdir(parents=True, exist_ok=True)
                cfg.mkdir(parents=True, exist_ok=True)
                write_trust_config(cfg, trusted_workspaces=[ws])
                helper_bin = _compile_attach_helper(ws)

                core_path = root / "cli_probe.core"
                gcore_bin = shutil.which("gcore")
                ptrace_ok, _ = check_ptrace_allowed(read_host_ptrace_scope())
                if gcore_bin and ptrace_ok:
                    helper_proc = subprocess.Popen(
                        [str(helper_bin)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        shell=False,
                    )
                    time.sleep(0.2)
                    prefix = root / "gcore_out"
                    gp = subprocess.run(
                        [gcore_bin, "-o", str(prefix), str(helper_proc.pid)],
                        capture_output=True,
                        text=True,
                        shell=False,
                        timeout=15,
                        check=False,
                    )
                    _terminate_proc(helper_proc)
                    helper_proc = None
                    generated = Path(f"{prefix}.{gp.returncode}")
                    cands = list(root.glob("gcore_out.*"))
                    if gp.returncode == 0 and cands:
                        core_path = cands[0]
                        real_core = True
                    _ = generated
                if not real_core:
                    core_path.write_bytes(b"\x7fELF" + b"\x00" * 64)

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws,
                    target=helper_bin,
                    extra_args=["--config-dir", str(cfg), "--core", str(core_path)],
                    timeout=18.0,
                ) as session:
                    try:
                        _assert_frame_responsive(session.frame)
                        if real_core:
                            wait_for(
                                lambda: _call_stack_non_empty(session.frame)
                                or _count_register_hex_cells(session.frame) > 0,
                                timeout=14.0,
                                interval=0.2,
                                description="GridLock --core post-mortem Call Stack or Registers populated",
                            )
                    finally:
                        _stop_session_if_active(session.frame)
                        _close_gridlock_cleanly(session)
        finally:
            _terminate_proc(helper_proc)

        leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
        self.assertEqual(leaked, [], f"Leaked child processes after --core: {leaked}")
        mode = "real gcore ELF" if real_core else "disposable ELF stub"
        rows = [{"check": "cli:--core", "details": f"loaded {mode}, 0 orphans", "status": "PASS"}]
        print("\n" + format_attach_remote_report(rows))
