"""Live AT-SPI2 mixin tests for Window panel actions, View Modes, and Toolbars.

Mixed into ``TestGuiChromeAndMenusLive`` in
``e2e/chrome/test_gui_chrome_and_menus.py`` (T-046).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from e2e.chrome.all_dialogs_helpers import _is_showing  # noqa: E402
from e2e.chrome.chrome_window_view_helpers import (  # noqa: E402
    audit_window_menu_inventory,
    collect_window_menu_structure,
    compile_stripped_sourceless_binary,
    EXPECTED_VIEW_MODE_LABELS,
    read_view_mode_radio_states,
    trigger_window_action,
    validate_exclusive_view_mode_radio,
)
from e2e.common.atspi_primitives import _safe_node_name  # noqa: E402
from e2e.common.pyatspi_harness import (  # noqa: E402
    find_all,
    find_first,
    GridLockSession,
    invoke_action,
    is_checked,
    is_enabled,
    set_spin_value,
    wait_for,
)
from e2e.config.sessions_resilience_helpers import _assert_frame_responsive  # noqa: E402


class ChromeWindowViewCasesMixin:
    """Mixin adding Window panel, 5 View Mode, Toolbar reset, and sourceless
    auto-switch live tests to ``TestGuiChromeAndMenusLive``.
    """

    def test_11_window_menu_pane_movement_float_redock_and_panel_submenus(
        self: Any,
    ) -> None:
        """Audit Window menu actions and exercise Move/Pop Out/Redock/Panels."""
        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_win_menu_") as td:
                root = Path(td).resolve()
                cfg = root / "cfg"
                ws = root / "ws"
                cfg.mkdir()
                ws.mkdir()
                (ws / "demo.c").write_text(
                    "int main(void) { return 0; }\n", encoding="utf-8"
                )

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    _assert_frame_responsive(s.frame)

                    # 1. Audit dynamic Window menu actions across all depth-1
                    # submenus.
                    direct, submenus = collect_window_menu_structure(s.frame)
                    ok, errors, total = audit_window_menu_inventory(
                        direct, submenus, min_total_actions=30
                    )
                    self.assertTrue(
                        ok,
                        f"Window menu audit failed ({total} actions): "
                        f"{errors}\ndirect={direct}\nsubmenus={submenus}",
                    )

                    # 2. Exercise Move Current Pane To -> Left, Right, Bottom.
                    # Activate a bottom detachable pane first so focusedHost is
                    # deterministic.
                    ws_panels = submenus["Workspace & Tool Panels"]
                    target_ws_panel = (
                        "Build Output"
                        if "Build Output" in ws_panels
                        else ws_panels[0]
                    )
                    trigger_window_action(
                        s.frame, "Workspace & Tool Panels", target_ws_panel
                    )
                    _assert_frame_responsive(s.frame)

                    for area in ("Left", "Right", "Bottom"):
                        trigger_window_action(
                            s.frame, "Move Current Pane To", area
                        )
                        _assert_frame_responsive(s.frame)

                    # 3. Pop Out / Float Current Pane -> assert floating window
                    # appears -> Redock Current Pane -> assert only 1 showing
                    # top-level window remains.
                    trigger_window_action(
                        s.frame, "Pop Out / Float Current Pane"
                    )
                    wait_for(
                        lambda: len([c for c in s.app if _is_showing(c)]) >= 2,
                        timeout=4.0,
                        interval=0.1,
                        description="floating pane top-level window showing",
                    )

                    trigger_window_action(s.frame, "Redock Current Pane")
                    wait_for(
                        lambda: len([c for c in s.app if _is_showing(c)]) == 1,
                        timeout=4.0,
                        interval=0.1,
                        description="floating pane redocked to main window",
                    )

                    # 4. Toggle a Sidebar Dock OFF then back ON via Window ->
                    # Sidebar Docks and verify actual panel visibility changes.
                    sidebar_names = submenus["Sidebar Docks"]
                    pick_dock = next(
                        (
                            nm
                            for nm in (
                                "Breakpoints",
                                "Symbols",
                                "Variables",
                                "Watch",
                                "Call Stack",
                            )
                            if nm in sidebar_names
                        ),
                        sidebar_names[0],
                    )
                    dock_panel = find_first(
                        s.frame, role="panel", name=pick_dock, max_depth=4
                    )
                    was_showing = (
                        dock_panel is not None and _is_showing(dock_panel)
                    )
                    trigger_window_action(s.frame, "Sidebar Docks", pick_dock)
                    wait_for(
                        lambda: (
                            (
                                p := find_first(
                                    s.frame,
                                    role="panel",
                                    name=pick_dock,
                                    max_depth=4,
                                )
                            )
                            is not None
                            and _is_showing(p)
                        )
                        != was_showing,
                        timeout=4.0,
                        interval=0.1,
                        description=(
                            f"Sidebar dock {pick_dock!r} visibility toggled"
                        ),
                    )
                    trigger_window_action(s.frame, "Sidebar Docks", pick_dock)
                    wait_for(
                        lambda: (
                            (
                                p := find_first(
                                    s.frame,
                                    role="panel",
                                    name=pick_dock,
                                    max_depth=4,
                                )
                            )
                            is not None
                            and _is_showing(p)
                        )
                        == was_showing,
                        timeout=4.0,
                        interval=0.1,
                        description=(
                            f"Sidebar dock {pick_dock!r} visibility restored"
                        ),
                    )

                    # 5. Exercise a Debug & HPC Panel and Workspace & Tool Panel
                    # action cleanly.
                    dbg_panels = submenus["Debug & HPC Panels"]
                    pick_dbg = (
                        "Memory View"
                        if "Memory View" in dbg_panels
                        else dbg_panels[0]
                    )
                    trigger_window_action(
                        s.frame, "Debug & HPC Panels", pick_dbg
                    )
                    _assert_frame_responsive(s.frame)

                    pick_tool = (
                        "Terminal" if "Terminal" in ws_panels else ws_panels[0]
                    )
                    trigger_window_action(
                        s.frame, "Workspace & Tool Panels", pick_tool
                    )
                    _assert_frame_responsive(s.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa

    def test_12_view_modes_toolbars_reset_and_sourceless_auto_switch(
        self: Any,
    ) -> None:
        """Exercise all 5 View Modes, Toolbars Reset, and sourceless auto-ASM."""
        from e2e.debugger.test_gui_debugger_edge_cases import _wait_for_stopped
        from e2e.debugger.test_gui_hpc_execution import (
            _add_function_breakpoint,
            _stop_session_if_active,
        )

        saved_qpa = os.environ.get("QT_QPA_PLATFORM")
        if os.environ.get("DISPLAY"):
            os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gl_view_modes_") as td:
                root = Path(td).resolve()
                cfg = root / "cfg"
                ws = root / "ws"
                cfg.mkdir()
                ws.mkdir()

                stripped_bin = compile_stripped_sourceless_binary(ws)
                if stripped_bin is None:
                    self.skipTest(
                        "No C compiler (gcc/clang/cc) available to build "
                        "stripped sourceless test binary"
                    )
                assert stripped_bin is not None

                with GridLockSession(
                    gridlock_bin=os.environ.get("GRIDLOCK_BIN"),
                    workspace=ws,
                    target=stripped_bin,
                    extra_args=["--config-dir", str(cfg)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as s:
                    _assert_frame_responsive(s.frame)
                    mb = find_first(s.frame, role="menu bar", max_depth=3)
                    self.assertIsNotNone(mb, "Menu bar not found")
                    view_menu = find_first(
                        mb, role="menu item", name="View", max_depth=2
                    )
                    self.assertIsNotNone(view_menu, "View menu not found")
                    vm_menu = find_first(
                        view_menu,
                        role="menu item",
                        name="View Mode",
                        max_depth=4,
                    )
                    self.assertIsNotNone(
                        vm_menu, "View -> View Mode submenu not found"
                    )

                    # 1. Exercise all 5 View Mode exclusive radio actions.
                    tb = find_first(
                        s.frame,
                        role="tool bar",
                        name="Main Toolbar",
                        max_depth=3,
                    )
                    self.assertIsNotNone(tb, "Main Toolbar missing")
                    expected_persp = {
                        "View Mode: Source Only": "SOURCE",
                        "View Mode: Split Source + Assembly": "DEBUG",
                        "View Mode: Assembly / CFG Only": "BINARY",
                        "View Mode: Decompiler Only": "BINARY",
                        "View Mode: Binary (CFG + Decompiler)": "BINARY",
                    }
                    for label in EXPECTED_VIEW_MODE_LABELS:
                        act = find_first(
                            vm_menu, role="menu item", name=label, max_depth=4
                        )
                        self.assertIsNotNone(
                            act, f"View -> View Mode -> {label!r} missing"
                        )
                        invoke_action(act)
                        wait_for(
                            lambda want=label: validate_exclusive_view_mode_radio(
                                read_view_mode_radio_states(s.frame), want
                            )[0],
                            timeout=4.0,
                            interval=0.05,
                            description=f"View Mode {label!r} exclusively active",
                        )
                        persp_btn = find_first(
                            tb,
                            role="check box",
                            name=expected_persp[label],
                            max_depth=2,
                        )
                        self.assertIsNotNone(persp_btn)
                        wait_for(
                            lambda b=persp_btn: is_checked(b),
                            timeout=3.0,
                            interval=0.05,
                            description=(
                                f"Perspective {expected_persp[label]} synced "
                                f"for {label}"
                            ),
                        )

                    # 2. Exercise View -> Toolbars -> toggle Main Toolbar OFF ->
                    # View -> Toolbars -> Reset Toolbars -> Main Toolbar back ON.
                    tb_menu = find_first(
                        view_menu,
                        role="menu item",
                        name="Toolbars",
                        max_depth=4,
                    )
                    self.assertIsNotNone(
                        tb_menu, "View -> Toolbars submenu not found"
                    )
                    main_tb_toggle = find_first(
                        tb_menu,
                        role="menu item",
                        name="Main Toolbar",
                        max_depth=4,
                    )
                    reset_tb_act = find_first(
                        tb_menu,
                        role="menu item",
                        name="Reset Toolbars",
                        max_depth=4,
                    )
                    self.assertIsNotNone(
                        main_tb_toggle,
                        "View -> Toolbars -> Main Toolbar toggle missing",
                    )
                    self.assertIsNotNone(
                        reset_tb_act,
                        "View -> Toolbars -> Reset Toolbars action missing",
                    )
                    invoke_action(main_tb_toggle)
                    wait_for(
                        lambda: not _is_showing(tb),
                        timeout=3.0,
                        interval=0.05,
                        description="Main Toolbar hidden via View -> Toolbars",
                    )
                    invoke_action(reset_tb_act)
                    wait_for(
                        lambda: _is_showing(tb),
                        timeout=4.0,
                        interval=0.05,
                        description="Main Toolbar restored by Reset Toolbars",
                    )

                    # 3. Verify sourceless-frame auto-switch: start in Source Only,
                    # pause on stripped binary with no DWARF line info, and assert
                    # GridLock automatically switches to Assembly / CFG Only.
                    src_act = find_first(
                        vm_menu,
                        role="menu item",
                        name="View Mode: Source Only",
                        max_depth=4,
                    )
                    invoke_action(src_act)
                    wait_for(
                        lambda: read_view_mode_radio_states(s.frame).get(
                            "View Mode: Source Only"
                        )
                        is True,
                        timeout=3.0,
                        interval=0.05,
                        description="Source Only active prior to sourceless stop",
                    )

                    if not shutil.which("gdb"):
                        self.skipTest(
                            "gdb not found for sourceless auto-switch step"
                        )

                    try:
                        spin = find_first(
                            tb,
                            role="spin button",
                            name="MPI Rank Count",
                            max_depth=2,
                        )
                        if spin is not None:
                            set_spin_value(spin, 1)
                        _add_function_breakpoint(s.frame, "main")
                        _add_function_breakpoint(s.frame, "sourceless_helper")
                        run_btn = find_first(
                            tb, role="button", name="Run", max_depth=2
                        )
                        self.assertIsNotNone(run_btn, "Run button missing")
                        invoke_action(run_btn, "Press")
                        _wait_for_stopped(s.frame, timeout=12.0)

                        # Force Source Only while paused at main, then continue
                        # into sourceless_helper (no DWARF line info) so
                        # handleStoppedFrameViewMode auto-switches to AsmCfgOnly.
                        invoke_action(src_act)
                        wait_for(
                            lambda: read_view_mode_radio_states(s.frame).get(
                                "View Mode: Source Only"
                            )
                            is True,
                            timeout=3.0,
                            interval=0.05,
                            description="Source Only forced before sourceless continue",
                        )
                        cont_btn = find_first(
                            tb, role="button", name="Continue", max_depth=2
                        )
                        self.assertIsNotNone(cont_btn, "Continue button missing")
                        invoke_action(cont_btn, "Press")
                        time.sleep(0.3)
                        _wait_for_stopped(s.frame, timeout=12.0)

                        wait_for(
                            lambda: read_view_mode_radio_states(s.frame).get(
                                "View Mode: Assembly / CFG Only"
                            )
                            is True,
                            timeout=6.0,
                            interval=0.1,
                            description=(
                                "Sourceless frame auto-switched to "
                                "View Mode: Assembly / CFG Only"
                            ),
                        )
                    finally:
                        _stop_session_if_active(s.frame)
        finally:
            if saved_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = saved_qpa
