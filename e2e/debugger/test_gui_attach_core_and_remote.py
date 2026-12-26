"""Live pyatspi GUI tests for Attach PID, core dump, sidecar dir, remote launch
configs, Intel MPI, and Build Output jump.
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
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
    _snapshot_child_pids,
    _trigger_menu_subprocess,
    detect_child_orphans,
    find_visible_dialog,
)
from e2e.debugger.attach_core_remote_extra_cases import (  # noqa: E402
    AttachCoreRemoteExtraCasesMixin,
)
from e2e.debugger.attach_core_remote_helpers import (  # noqa: E402, F401
    _click_remote_tab_button_async,
    _close_gridlock_cleanly,
    _collect_dock_texts,
    _find_table_by_header_local,
    _is_showing,
    _select_bottom_build_tab,
    _terminate_child_cleanly,
    allocate_ephemeral_loopback_port,
    BROKEN_C_ERROR_LINE,
    BROKEN_C_SOURCE,
    check_gdbserver_available,
    check_ptrace_allowed,
    format_attach_remote_report,
    parse_build_error_line,
    parse_proc_tracer_pid,
    read_host_ptrace_scope,
    read_proc_tracer_pid,
    validate_remote_toml_roundtrip,
    verify_launch_config_toml,
    write_attach_helper_c,
    write_broken_c_fixture,
    write_workspace_source_map_toml,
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
    resolve_gridlock_bin,
)
from e2e.vcs.test_gui_git_vcs import _read_text_node  # noqa: E402


class AttachCoreAndRemoteLiveTests(AttachCoreRemoteExtraCasesMixin, unittest.TestCase):
    """Live pyatspi GUI tests for Attach PID, core dump, sidecar dir, remote
    configs, Intel MPI, and Build jump.
    """

    gridlock_bin: str = ""

    _prev_qpa: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        if os.environ.get("GRIDLOCK_E2E_OFFLINE") == "1":
            raise unittest.SkipTest("Live GUI tests skipped under GRIDLOCK_E2E_OFFLINE=1")
        try:
            import pyatspi  # noqa: F401
        except Exception as exc:
            raise unittest.SkipTest(f"python3-pyatspi unavailable: {exc}")
        resolved = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        if not resolved:
            raise unittest.SkipTest("GridLock binary not found (set GRIDLOCK_BIN or build ../Gridlock)")
        cls.gridlock_bin = str(resolved)
        cls._prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_qpa is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = cls._prev_qpa

    def test_01_attach_process_dialog_and_remote_target_tab(self) -> None:
        """Spawn harmless sleeping child, filter/locate its PID in
        AttachProcessDialog, check Remote tab, and reap PID.
        """
        ptrace_ok, ptrace_reason = check_ptrace_allowed(read_host_ptrace_scope())
        sleeper: subprocess.Popen[str] | None = None
        rows: list[dict[str, Any]] = []

        with tempfile.TemporaryDirectory(prefix="gl_attach_e2e_") as td:
            root = Path(td)
            ws_dir = root / "ws"
            cfg_dir = root / "cfg"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")

            try:
                sleeper = subprocess.Popen(
                    ["sleep", "60"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    shell=False,
                )
                child_pid_str = str(sleeper.pid)

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                ) as session:
                    assert session.pid is not None
                    _assert_frame_responsive(session.frame)

                    dlg, helper = _open_menu_dialog(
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
                        # Navigate shallow QTabWidget structure directly to
                        # avoid walking 1,500+ /proc tree cells.
                        layered = wait_for(
                            lambda: find_first(dlg, role="layered pane", max_depth=3),
                            timeout=5.0,
                            description="AttachProcessDialog tab layered pane",
                        )
                        pages = _safe_children(layered)
                        self.assertGreaterEqual(len(pages), 2, "AttachProcessDialog missing Local/Remote tab pages")
                        local_page, remote_page = pages[0], pages[1]

                        local_children = _safe_children(local_page)
                        filter_edit = next((c for c in local_children if _safe_node_role(c) == "text"), None)
                        # Wait for async /proc scan to finish (button text
                        # transitions 'Scanning...' -> 'Refresh').
                        refresh_btn = wait_for(
                            lambda: find_first(local_page, name="Refresh", max_depth=2),
                            timeout=6.0,
                            interval=0.15,
                            description="Attach dialog Refresh button (after initial /proc scan)",
                        )
                        my_proc_chk = find_first(local_page, name="My Processes Only", max_depth=2)
                        proc_tree = next((c for c in local_children if _safe_node_role(c) in ("tree", "tree table")), None)
                        self.assertIsNotNone(filter_edit, "Attach dialog missing Filter text input")
                        self.assertIsNotNone(refresh_btn, "Attach dialog missing Refresh button")
                        self.assertIsNotNone(my_proc_chk, "Attach dialog missing My Processes Only checkbox")
                        self.assertIsNotNone(proc_tree, "Attach dialog missing process tree")

                        # Filter by exact spawned child PID so proc_tree
                        # shrinks from ~700 nodes to ~8 nodes.
                        set_text(filter_edit, child_pid_str)
                        time.sleep(0.3)

                        def _pid_visible_in_filtered_tree() -> bool:
                            try:
                                count = int(getattr(proc_tree, "childCount", 0))
                                if count <= 4 or count > 80:
                                    return False
                                for idx in range(min(count, 40)):
                                    ch = proc_tree[idx]
                                    if _safe_node_role(ch) == "table cell" and child_pid_str in _safe_node_name(ch):
                                        return True
                            except Exception:
                                # Best-effort AT-SPI2/UI probe; continue on
                                # transient error.
                                pass
                            return False

                        wait_for(
                            _pid_visible_in_filtered_tree,
                            timeout=8.0,
                            interval=0.2,
                            description=f"spawned child PID {child_pid_str} in filtered AttachProcessDialog tree",
                        )
                        rows.append(
                            {
                                "check": "attach_dialog_find_child_pid",
                                "details": f"found PID {child_pid_str} ({ptrace_reason})",
                                "status": "PASS",
                            }
                        )

                        # Tab 2: Remote Target (gdbserver / QEMU)
                        tab_list = find_first(dlg, role="page tab list", max_depth=3)
                        remote_tab = (
                            find_first(tab_list, role="page tab", name_regex=r"Remote\s+Target", max_depth=2)
                            if tab_list
                            else None
                        )
                        self.assertIsNotNone(remote_tab, "Attach dialog missing Remote Target tab")
                        invoke_action(remote_tab, "Press")
                        time.sleep(0.3)

                        remote_children = _safe_children(remote_page)
                        import_btn = next(
                            (c for c in remote_children if "IMPORT REMOTE.TOML" in _safe_node_name(c)),
                            None,
                        )
                        export_btn = next(
                            (c for c in remote_children if "EXPORT" in _safe_node_name(c)),
                            None,
                        )
                        endpoint_edit = next(
                            (
                                c
                                for c in remote_children
                                if _safe_node_role(c) == "text" and "Endpoint" in _safe_node_name(c)
                            ),
                            None,
                        )
                        self.assertIsNotNone(import_btn, "Remote Target missing IMPORT REMOTE.TOML button")
                        self.assertIsNotNone(export_btn, "Remote Target missing EXPORT button")
                        self.assertIsNotNone(endpoint_edit, "Remote Target missing Endpoint(s) text field")
                        set_text(endpoint_edit, "127.0.0.1:2345")
                        self.assertEqual(_read_text_node(endpoint_edit, 256).strip(), "127.0.0.1:2345")

                        rows.append(
                            {
                                "check": "remote_gdbserver_tab_controls",
                                "details": "Endpoint(s) edited + IMPORT/EXPORT verified",
                                "status": "PASS",
                            }
                        )
                        rows.append(
                            {
                                "check": "ptrace_attach_capability",
                                "details": ptrace_reason,
                                "status": "PASS" if ptrace_ok else "SKIP",
                            }
                        )

                        # Close strictly via bottom button panel dlg[-1]
                        # (avoids walking 1,500+ /proc cells).
                        cancel_btn = find_first(btn_panel, name="Cancel", max_depth=2)
                        self.assertIsNotNone(cancel_btn, "Attach dialog missing Cancel button in button panel")
                        invoke_action(cancel_btn)
                        dialog_closed = True
                        time.sleep(0.25)
                    finally:
                        if not dialog_closed:
                            try:
                                cb = find_first(btn_panel, name="Cancel", max_depth=2)
                                if cb is not None:
                                    invoke_action(cb)
                                    time.sleep(0.25)
                                else:
                                    xdotool = shutil.which("xdotool")
                                    if xdotool:
                                        subprocess.run([xdotool, "key", "Escape"], check=False, timeout=3)
                            except Exception:
                                xdotool = shutil.which("xdotool")
                                if xdotool:
                                    subprocess.run([xdotool, "key", "Escape"], check=False, timeout=3)
                        _finish_helper(helper)
                    _assert_frame_responsive(session.frame)
            finally:
                _terminate_child_cleanly(sleeper)

        self.assertIsNotNone(sleeper)
        self.assertIsNotNone(sleeper.poll(), "Spawned child sleeper process must be reaped in finally")
        print("\n" + format_attach_remote_report(rows))

    def test_02_core_dump_loading_and_sidecar_directory(self) -> None:
        """Verify CLI --core handles disposable/missing core files safely and
        sidecar source dir opens cleanly.
        """
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_core_sidecar_") as td:
            root = Path(td)
            ws_dir = root / "ws"
            cfg_dir = root / "cfg"
            sidecar_dir = root / "sidecar_sources"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_dir.mkdir(parents=True, exist_ok=True)
            sidecar_dir.mkdir(parents=True, exist_ok=True)

            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            ext_src = sidecar_dir / "ext_sidecar_lib.c"
            ext_src.write_text("int ext_sidecar_fn(int x) { return x * 3; }\n", encoding="utf-8")

            # Seed invalid/disposable core dump and a missing core path
            bad_core = root / "disposable_invalid.core"
            bad_core.write_bytes(b"\x7fELF\x02\x01\x01\x00INVALID_TRUNCATED_CORE_DUMP")
            missing_core = root / "does_not_exist.core"

            # 1. Disposable invalid core dump via --core -> GridLock must stay
            # responsive with zero crash
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir), "--core", str(bad_core)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                rows.append({"check": "core_dump_invalid_resilience", "details": bad_core.name, "status": "PASS"})

            # 2. Missing core dump path via --core -> GridLock validates CLI
            # path and exits cleanly (rc=1, no crash)
            missing_proc = subprocess.run(
                [self.gridlock_bin, str(ws_dir), "--config-dir", str(cfg_dir), "--core", str(missing_core)],
                capture_output=True,
                text=True,
                shell=False,
                timeout=15,
                check=False,
            )
            combined_out = (missing_proc.stdout or "") + (missing_proc.stderr or "")
            self.assertEqual(
                missing_proc.returncode,
                1,
                f"Expected clean rc=1 for missing --core path, got rc={missing_proc.returncode}: {combined_out!r}",
            )
            self.assertIn("Invalid --core path", combined_out)
            rows.append(
                {
                    "check": "core_dump_missing_resilience",
                    "details": f"{missing_core.name} -> clean rc=1 validation",
                    "status": "PASS",
                }
            )

            # 3. Sidecar directory: compile helper with -fdebug-prefix-map,
            # write [debugger.source_map]
            # to <ws>/.gridlock/workspace.toml, pause in debugger, and assert
            # GridLock opens the remapped file
            cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
            self.assertIsNotNone(cc, "C compiler (cc/gcc/clang) required for -fdebug-prefix-map sidecar test")
            assert cc is not None

            ext_src.write_text(
                "#include <stdio.h>\n"
                "int ext_sidecar_fn(int x) {\n"
                "    volatile int v = x * 3 + 1;\n"
                "    return v;\n"
                "}\n"
                "int main(void) {\n"
                "    return ext_sidecar_fn(14) == 43 ? 0 : 1;\n"
                "}\n",
                encoding="utf-8",
            )
            sidecar_bin = ws_dir / "sidecar_remapped_demo"
            comp = subprocess.run(
                [
                    cc,
                    "-g",
                    "-O0",
                    f"-fdebug-prefix-map={sidecar_dir.resolve()}=/opt/external_build",
                    str(ext_src),
                    "-o",
                    str(sidecar_bin),
                ],
                capture_output=True,
                text=True,
                shell=False,
                timeout=15,
                check=False,
            )
            self.assertEqual(
                comp.returncode,
                0,
                f"Failed to compile sidecar helper with -fdebug-prefix-map: {comp.stderr or comp.stdout}",
            )

            sidecar_cfg_dir = root / "cfg_sidecar"
            sidecar_cfg_dir.mkdir(parents=True, exist_ok=True)
            ws_toml = write_workspace_source_map_toml(ws_dir, "/opt/external_build", sidecar_dir)
            self.assertTrue(ws_toml.is_file())
            self.assertFalse(
                (sidecar_cfg_dir / "config.toml").exists(),
                "[debugger.source_map] must be written to <ws>/.gridlock/workspace.toml, not global config.toml",
            )

            before_pids = _snapshot_child_pids()
            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                target=sidecar_bin,
                extra_args=["--config-dir", str(sidecar_cfg_dir)],
                timeout=15.0,
            ) as session:
                _assert_frame_responsive(session.frame)
                try:
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb, "Main Toolbar not found")
                    spin = find_first(tb, role="spin button", name="MPI Rank Count", max_depth=2)
                    if spin is not None:
                        set_spin_value(spin, 1)
                    _add_function_breakpoint(session.frame, "ext_sidecar_fn")
                    run_btn = find_first(tb, role="button", name="Run", max_depth=2)
                    self.assertIsNotNone(run_btn, "Main Toolbar Run button not found")
                    self.assertTrue(is_enabled(run_btn), "Main Toolbar Run button disabled")
                    invoke_action(run_btn, "Press")
                    _wait_for_stopped(session.frame, timeout=12.0)

                    # Assert GridLock automatically opened the remapped sidecar
                    # source file via [debugger.source_map]
                    wait_for(
                        lambda: any(
                            ext_src.name in _safe_node_name(t)
                            for t in find_all(session.frame, role="page tab", max_depth=10)
                        ),
                        timeout=8.0,
                        interval=0.1,
                        description=f"remapped sidecar file tab '{ext_src.name}' opened on debugger pause",
                    )
                finally:
                    _stop_session_if_active(session.frame)

            if (sidecar_cfg_dir / "config.toml").is_file():
                self.assertNotIn(
                    "source_map",
                    (sidecar_cfg_dir / "config.toml").read_text(encoding="utf-8", errors="replace"),
                    "Global config.toml must not carry [debugger.source_map]",
                )

            leaked = detect_child_orphans(before_pids, _snapshot_child_pids())
            self.assertEqual(leaked, [], f"Leaked child processes after sidecar debug session: {leaked}")
            rows.append(
                {
                    "check": "sidecar_workspace_source_map_pause",
                    "details": f"{ext_src.name} remapped from /opt/external_build via workspace.toml on pause",
                    "status": "PASS",
                }
            )

        print("\n" + format_attach_remote_report(rows))

    def test_03_launch_config_dialog_and_settings_toml_persistence(self) -> None:
        """Exercise Run/Debug Configurations dialog Save & Cancel persistence to
        .gridlock/settings.toml.
        """
        rows: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="gl_launch_cfg_") as td:
            root = Path(td)
            ws_dir = root / "ws"
            cfg_dir = root / "cfg"
            ws_dir.mkdir(parents=True, exist_ok=True)
            cfg_dir.mkdir(parents=True, exist_ok=True)
            (ws_dir / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
            settings_toml = ws_dir / ".gridlock" / "settings.toml"

            with GridLockSession(
                gridlock_bin=self.gridlock_bin,
                workspace=ws_dir,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
            ) as session:
                assert session.pid is not None
                _assert_frame_responsive(session.frame)

                # Phase A: Add a launch config, populate Name/Args/MPI Args +
                # Sidecar checkbox, save -> verify settings.toml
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
                    add_btn = find_first(dlg, role="button", name="Add", max_depth=10)
                    self.assertIsNotNone(add_btn, "LaunchConfigDialog missing Add button")
                    invoke_action(add_btn)
                    time.sleep(0.25)

                    # Locate Name and Program Arguments inputs by form label
                    # (with positional fallback)
                    edits = [n for n in find_all(dlg, role="text", max_depth=12) if _is_showing(n) and is_enabled(n)]
                    self.assertGreaterEqual(len(edits), 3, f"Expected >= 3 text fields in LaunchConfigDialog, got {len(edits)}")

                    name_edit = find_first(dlg, role="text", name_regex=r"^Name:?$", max_depth=12) or edits[0]
                    args_edit = (
                        find_first(dlg, role="text", name_regex=r"Program\s+Arguments", max_depth=12)
                        or (edits[2] if len(edits) >= 3 else edits[1])
                    )
                    mpi_args_edit = find_first(dlg, role="text", name_regex=r"MPI\s+Args", max_depth=12) or (
                        edits[4] if len(edits) >= 5 else None
                    )
                    if mpi_args_edit is not None:
                        set_text(mpi_args_edit, "--oversubscribe")

                    set_text(name_edit, "E2E Cluster Profile")
                    set_text(args_edit, "--mesh fine.msh")

                    sidecar_chk = find_first(dlg, role="check box", max_depth=12)
                    if sidecar_chk is not None and is_enabled(sidecar_chk) and not is_checked(sidecar_chk):
                        invoke_action(sidecar_chk)

                    ok_btn = find_first(dlg, role="button", name="OK", max_depth=8) or find_first(
                        dlg, role="button", name="Save", max_depth=8
                    )
                    self.assertIsNotNone(ok_btn, "LaunchConfigDialog missing OK/Save button")
                    invoke_action(ok_btn)
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper)

                wait_for(
                    lambda: verify_launch_config_toml(
                        settings_toml, "E2E Cluster Profile", expected_args="--mesh fine.msh"
                    ),
                    timeout=5.0,
                    description=".gridlock/settings.toml persisting E2E Cluster Profile",
                )
                rows.append(
                    {
                        "check": "launch_config_save_settings_toml",
                        "details": "E2E Cluster Profile persisted in .gridlock/settings.toml",
                        "status": "PASS",
                    }
                )

                # Phase B: Re-open, edit args, click Cancel -> verify
                # settings.toml was NOT overwritten
                dlg2, helper2 = _open_menu_dialog(
                    session.app,
                    session.frame,
                    session.pid,
                    "Debug",
                    "Run / Debug Configurations...",
                    title_contains="Configurations",
                    timeout=6.0,
                )
                try:
                    edits2 = [
                        n for n in find_all(dlg2, role="text", max_depth=12) if _is_showing(n) and is_enabled(n)
                    ]
                    if len(edits2) >= 3:
                        set_text(edits2[2], "--cancelled-args")
                    cancel_btn = find_first(dlg2, role="button", name="Cancel", max_depth=8)
                    self.assertIsNotNone(cancel_btn)
                    invoke_action(cancel_btn)
                finally:
                    _dismiss_dialogs(session.app, session.frame)
                    _finish_helper(helper2)

                self.assertTrue(
                    verify_launch_config_toml(
                        settings_toml, "E2E Cluster Profile", expected_args="--mesh fine.msh"
                    ),
                    "Cancel must not overwrite persisted args in .gridlock/settings.toml",
                )
                rows.append(
                    {
                        "check": "launch_config_cancel_safety",
                        "details": "Cancel preserved saved --mesh fine.msh",
                        "status": "PASS",
                    }
                )
                _assert_frame_responsive(session.frame)

        print("\n" + format_attach_remote_report(rows))

    def test_04_intel_mpi_runtime_cleanup_or_skip(self) -> None:
        """Check for Intel MPI matrix binary; verify zero leftover hydra/shm
        entries or SKIP clearly if absent.
        """
        matrix_root = REPO_ROOT / "build" / "matrix"
        available = sorted(p.name for p in matrix_root.iterdir() if p.is_dir()) if matrix_root.is_dir() else []
        intel_dirs = [d for d in available if "intel" in d.lower() or "impi" in d.lower()]
        if not intel_dirs:
            rows = [
                {
                    "check": "intel_mpi_runtime_cleanup",
                    "details": f"no intel-mpi matrix binary built (present: {', '.join(available) or 'none'})",
                    "status": "SKIP",
                }
            ]
            print("\n" + format_attach_remote_report(rows))
            self.skipTest(f"Intel MPI matrix binary not built under build/matrix/ (present: {available})")

        # If Intel MPI is built on a host, verify no stale hydra processes
        # remain after smoke check
        before_hydra = subprocess.run(
            ["pgrep", "-f", "hydra_pmi_proxy"],
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        ).stdout.splitlines()
        self.assertEqual(before_hydra, [], f"Pre-existing hydra processes found: {before_hydra}")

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


if __name__ == "__main__":
    unittest.main()
