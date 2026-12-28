"""Additional live test case mixin for
e2e/build/test_gui_build_systems_and_wizard.py.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = E2E_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.build.build_colors_wizard_helpers import (
    accept_open_project_in_this_window_if_prompted,
)
from e2e.build.build_wizard_helpers import (  # noqa: E402
    _assert_zero_orphan_pids,
    _get_x11_window_size,
    _invoke_menu_item,
    _list_x11_window_ids,
    _read_node_text,
    _wait_build_settled,
    _write_args_probe_binary,
    detect_build_tools,
)
from e2e.build.test_gui_make_autotools import (  # noqa: E402
    _select_build_bottom_tab,
)
from e2e.chrome.test_gui_all_dialogs import (  # noqa: E402
    _finish_helper,
    _trigger_menu_subprocess,
)
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_enabled,
    set_text,
    wait_for,
)
from e2e.config.test_gui_sessions_and_resilience import (  # noqa: E402
    _assert_frame_responsive,
    _snapshot_child_pids,
)
from e2e.debugger.test_gui_hpc_execution import (  # noqa: E402
    _stop_session_if_active,
)
from e2e.plugins.test_gui_workspace_trust import (  # noqa: E402
    write_trust_config,
)
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
)


class BuildWizardExtraCasesMixin:
    """Additional live test cases mixed into TestGuiBuildSystemsAndWizardLive."""

    def test_05_project_wizard_scaffold_and_compile(self) -> None:
        """Scaffold a real project via File -> New Project... inside temp dir,
        verify files on disk, and compile it.
        """
        tools = detect_build_tools()
        if not tools["cmake"] or not tools["gcc"]:
            self.skipTest("cmake and a C/C++ compiler are required to compile scaffolded ProjectWizard project")

        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_wizard_e2e_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                init_ws = root / "init_ws"
                wizard_base = root / "wizard_projects"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                init_ws.mkdir(parents=True, exist_ok=True)
                wizard_base.mkdir(parents=True, exist_ok=True)
                proj_name = "wizard_e2e_app"
                expected_proj_dir = (wizard_base / proj_name).resolve()
                write_trust_config(cfg_dir, trusted_workspaces=[init_ws.resolve(), expected_proj_dir])

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=init_ws,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    helper = _trigger_menu_subprocess(session.pid, "File", "New Project...")
                    try:
                        wiz_dlg = wait_for(
                            lambda: next(
                                (
                                    w
                                    for w in _safe_children(session.app)
                                    if _safe_node_role(w).lower() == "dialog" and _safe_node_name(w) == "New Project"
                                ),
                                None,
                            ),
                            timeout=8.0,
                            interval=0.1,
                            description="New Project wizard dialog opened",
                        )

                        # Redesigned 3-step New Project wizard (Prompt 722):
                        # Step 0 (Project Type) -> Step 1 (Language & Runtime)
                        # -> Step 2 (Location & Create).
                        for step_label in ("Step 1 (Language & Runtime)", "Step 2 (Location & Create)"):
                            next_btn = wait_for(
                                lambda: find_first(
                                    wiz_dlg,
                                    role="button",
                                    name="Next wizard step",
                                    max_depth=12,
                                ),
                                timeout=4.0,
                                interval=0.1,
                                description=f"Next button to reach {step_label}",
                            )
                            invoke_action(next_btn)
                            time.sleep(0.15)

                        name_edit = wait_for(
                            lambda: find_first(
                                wiz_dlg, role="text", name="Project Name", max_depth=14
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="ProjectWizard Project Name input on Step 2",
                        )
                        base_edit = wait_for(
                            lambda: find_first(
                                wiz_dlg, role="text", name="Project Location", max_depth=14
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="ProjectWizard Project Location input on Step 2",
                        )

                        set_text(name_edit, proj_name)
                        set_text(base_edit, str(wizard_base))
                        wait_for(
                            lambda: any(
                                proj_name in _safe_node_name(lbl)
                                and str(wizard_base) in _safe_node_name(lbl)
                                for lbl in find_all(wiz_dlg, role="label", max_depth=14)
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="ProjectWizard resolved project path label",
                        )

                        create_btn = wait_for(
                            lambda: find_first(
                                wiz_dlg, role="button", name="Create Project", max_depth=12
                            ),
                            timeout=4.0,
                            interval=0.1,
                            description="Create Project button in ProjectWizard",
                        )
                        self.assertTrue(is_enabled(create_btn), "Create Project button is disabled")
                        invoke_action(create_btn)

                        wait_for(
                            lambda: all(
                                _safe_node_name(w) != "New Project"
                                for w in _safe_children(session.app)
                                if _safe_node_role(w).lower() == "dialog"
                            ),
                            timeout=10.0,
                            interval=0.1,
                            description="ProjectWizard closed after scaffolding",
                        )
                    finally:
                        _finish_helper(helper)
                    accept_open_project_in_this_window_if_prompted(session.app, timeout=2.5)

                    # Assert scaffolded project tree exists on disk.
                    self.assertTrue(expected_proj_dir.is_dir(), f"Scaffolded project directory missing: {expected_proj_dir}")
                    self.assertTrue((expected_proj_dir / "CMakeLists.txt").is_file(), "Scaffolded CMakeLists.txt missing")
                    self.assertTrue((expected_proj_dir / ".gitignore").is_file(), "Scaffolded .gitignore missing")
                    src_file = expected_proj_dir / "src" / "main.cpp"
                    if not src_file.is_file():
                        src_file = expected_proj_dir / "src" / "main.c"
                    self.assertTrue(src_file.is_file(), f"Scaffolded primary source file missing under {expected_proj_dir / 'src'}")

                    # Compile the scaffolded project directly via GridLock's
                    # Tools -> Build Target!
                    _invoke_menu_item(session.frame, "Tools", "Build Target")
                    _select_build_bottom_tab(session.frame, timeout=6.0)
                    _wait_build_settled(
                        session.frame,
                        must_contain=("cmake", "--build"),
                        expect_success=True,
                        timeout=60.0,
                        description="Scaffolded ProjectWizard CMake project compiled cleanly",
                    )
                    built_bin = expected_proj_dir / "build" / proj_name
                    self.assertTrue(
                        built_bin.is_file() and os.access(built_bin, os.X_OK),
                        f"Expected compiled executable from ProjectWizard scaffold at {built_bin}",
                    )
                    _assert_frame_responsive(session.frame)
        finally:
            _assert_zero_orphan_pids(before_pids, "test_05_project_wizard_scaffold_and_compile")

        self._rows.append(
            {
                "check": "project_wizard_scaffold_compile",
                "details": "File -> New Project... scaffolded CMakeLists.txt/src/main.cpp/.gitignore & compiled cleanly",
                "status": "PASS",
            }
        )

    def test_06_toolbar_launch_options_popover_args_cwd_and_stop_at_main(self) -> None:
        """Configure --args, CWD, and Stop at main() via #toolbarLaunchOptionsBtn
        ('Config') and verify runtime delivery.
        """
        tools = detect_build_tools()
        if not tools["gcc"] or not shutil.which("gdb"):
            self.skipTest("gcc and gdb are required for Launch Options popover live execution test")
        xdotool = shutil.which("xdotool")
        if not xdotool:
            self.skipTest("xdotool is required to interact with QToolButton::InstantPopup menu without blocking AT-SPI2")

        import pyatspi  # type: ignore[import-not-found]

        before_pids = _snapshot_child_pids()
        try:
            with tempfile.TemporaryDirectory(prefix="gl_popover_e2e_") as td:
                root = Path(td)
                cfg_dir = root / "cfg"
                ws_dir = root / "ws_pop"
                custom_cwd = ws_dir / "run_cwd"
                cfg_dir.mkdir(parents=True, exist_ok=True)
                custom_cwd.mkdir(parents=True, exist_ok=True)
                probe_bin = _write_args_probe_binary(ws_dir)
                write_trust_config(cfg_dir, trusted_workspaces=[ws_dir.resolve()])

                expected_args = "--alpha 42 --beta gridlock_popover_token"
                out_file = custom_cwd / "args_probe_out.txt"

                with GridLockSession(
                    gridlock_bin=self.gridlock_bin,
                    workspace=ws_dir,
                    target=probe_bin,
                    extra_args=["--config-dir", str(cfg_dir), "--ranks", "1"],
                    timeout=18.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    _assert_frame_responsive(session.frame)
                    assert session.pid is not None
                    try:
                        # 1. Activate main window and open
                        # #toolbarLaunchOptionsBtn ('Config') via WINDOW_COORDS
                        # click.
                        wids_before = _list_x11_window_ids(xdotool, session.pid)
                        self.assertTrue(wids_before, "No X11 window found for GridLock PID")
                        main_wid = sorted(wids_before)[0]
                        subprocess.run([xdotool, "windowactivate", "--sync", main_wid], shell=False, check=False, timeout=4.0)
                        time.sleep(0.2)

                        cfg_btn = find_first(session.frame, role="push button menu", name="Config", max_depth=8)
                        if cfg_btn is None:
                            cfg_btn = find_first(session.frame, name="Config", max_depth=8)
                        self.assertIsNotNone(cfg_btn, "Toolbar Launch Options 'Config' button not found")
                        wbb = cfg_btn.queryComponent().getExtents(pyatspi.WINDOW_COORDS)
                        rx = int(wbb.x + max(6, wbb.width // 2))
                        ry = int(wbb.y + max(4, wbb.height // 2))
                        subprocess.run(
                            [xdotool, "mousemove", "--window", main_wid, str(rx), str(ry), "click", "1"],
                            shell=False,
                            check=False,
                            timeout=4.0,
                        )

                        pop_wid = wait_for(
                            lambda: next(iter(_list_x11_window_ids(xdotool, session.pid) - wids_before), None),
                            timeout=6.0,
                            interval=0.1,
                            description="Toolbar Launch Options popover X11 window opened",
                        )
                        pop_w, pop_h = _get_x11_window_size(xdotool, pop_wid)
                        self.assertGreaterEqual(pop_w, 240, f"Unexpectedly narrow Launch Options popover: {pop_w}x{pop_h}")
                        self.assertGreaterEqual(pop_h, 110, f"Unexpectedly short Launch Options popover: {pop_w}x{pop_h}")

                        # 2. Populate Row 1 (Program Arguments --args) and Row
                        # 2 (Working Directory);
                        # Row 3 (Stop at main()) is checked by default and
                        # exercised during Debug -> Run Target below.
                        field_x = str(int(pop_w * 0.65))
                        args_y = str(int(pop_h * 0.14))
                        cwd_y = str(int(pop_h * 0.34))
                        subprocess.run(
                            [xdotool, "mousemove", "--window", pop_wid, field_x, args_y, "click", "1"],
                            shell=False,
                            check=False,
                            timeout=4.0,
                        )
                        time.sleep(0.1)
                        subprocess.run([xdotool, "key", "ctrl+a"], shell=False, check=False, timeout=4.0)
                        subprocess.run(
                            [xdotool, "type", "--delay", "8", "--", expected_args],
                            shell=False,
                            check=False,
                            timeout=8.0,
                        )
                        time.sleep(0.1)
                        subprocess.run(
                            [xdotool, "mousemove", "--window", pop_wid, field_x, cwd_y, "click", "1"],
                            shell=False,
                            check=False,
                            timeout=4.0,
                        )
                        time.sleep(0.1)
                        subprocess.run([xdotool, "key", "ctrl+a"], shell=False, check=False, timeout=4.0)
                        subprocess.run(
                            [xdotool, "type", "--delay", "8", "--", str(custom_cwd.resolve())],
                            shell=False,
                            check=False,
                            timeout=8.0,
                        )
                        time.sleep(0.1)

                        # Dismiss popover with Escape -> fires
                        # QMenu::aboutToHide -> persistLaunchOpts().
                        subprocess.run([xdotool, "key", "Escape"], shell=False, check=False, timeout=4.0)
                        wait_for(
                            lambda: pop_wid not in _list_x11_window_ids(xdotool, session.pid),
                            timeout=5.0,
                            interval=0.1,
                            description="Toolbar Launch Options popover closed",
                        )

                        # 3. Verify persistence in <ws>/.gridlock/settings.toml
                        # (camelCase project keys).
                        settings_path = ws_dir / ".gridlock" / "settings.toml"
                        wait_for(
                            lambda: settings_path.is_file()
                            and "gridlock_popover_token" in settings_path.read_text(encoding="utf-8"),
                            timeout=5.0,
                            interval=0.1,
                            description="Launch Options persisted to .gridlock/settings.toml",
                        )
                        parsed = tomllib.loads(settings_path.read_text(encoding="utf-8"))
                        proj_tbl = parsed.get("project", parsed)
                        saved_args = str(
                            proj_tbl.get("targetArguments")
                            or proj_tbl.get("programArguments")
                            or proj_tbl.get("target_arguments")
                            or ""
                        )
                        saved_wd = str(proj_tbl.get("workingDirectory") or proj_tbl.get("working_directory") or "")
                        self.assertIn("gridlock_popover_token", saved_args)
                        self.assertEqual(Path(saved_wd).resolve(), custom_cwd.resolve())

                        # 4. Launch with Run Target (zero user breakpoints) ->
                        # verify Stop at main() pauses before file write!
                        _invoke_menu_item(session.frame, "Debug", "Run Target")
                        wait_for(
                            lambda: (
                                (cont := find_first(session.frame, role="button", name="Continue", max_depth=8))
                                is not None
                                and is_enabled(cont)
                            ),
                            timeout=18.0,
                            interval=0.15,
                            description="Debugger paused at main() via Stop at main()",
                        )
                        # Give stop event a brief beat to settle and confirm
                        # program has not run past main() yet.
                        time.sleep(0.35)
                        self.assertFalse(
                            out_file.exists(),
                            "args_probe_out.txt already existed while supposedly stopped at main()",
                        )

                        # 5. Continue execution to completion via Debug ->
                        # Continue -> assert exact --args and CWD delivered!
                        _invoke_menu_item(session.frame, "Debug", "Continue")

                        wait_for(
                            lambda: out_file.is_file() and "ARG=gridlock_popover_token" in out_file.read_text(encoding="utf-8"),
                            timeout=12.0,
                            interval=0.15,
                            description="args_probe wrote exact --args inside custom CWD",
                        )
                        lines = [ln.strip() for ln in out_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
                        cwd_line = next((ln.split("=", 1)[1] for ln in lines if ln.startswith("CWD=")), "")
                        got_args = [ln.split("=", 1)[1] for ln in lines if ln.startswith("ARG=")]
                        self.assertEqual(Path(cwd_line).resolve(), custom_cwd.resolve())
                        self.assertEqual(got_args, ["--alpha", "42", "--beta", "gridlock_popover_token"])
                        _assert_frame_responsive(session.frame)
                    finally:
                        # Cleanly terminate any active debug session and allow
                        # MainWindow/GdbRankCoordinator
                        # destructors to reap rank GDB processes before
                        # GridLockSession.__exit__.
                        _stop_session_if_active(session.frame)
                        try:
                            _invoke_menu_item(session.frame, "File", "Exit")
                            if session.proc is not None:
                                session.proc.wait(timeout=6.0)
                        except Exception:
                            # Best-effort process cleanup; File -> Exit may close
                            # the AT-SPI2 peer before returning the D-Bus reply.
                            pass
        finally:
            _assert_zero_orphan_pids(before_pids, "test_06_toolbar_launch_options_popover_args_cwd_and_stop_at_main")

        self._rows.append(
            {
                "check": "toolbar_launch_options_popover",
                "details": "Config popover -> --args + custom CWD + Stop at main() paused then delivered exact argv/CWD",
                "status": "PASS",
            }
        )
