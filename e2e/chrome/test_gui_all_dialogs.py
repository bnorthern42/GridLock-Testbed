"""Live pyatspi GUI audit across all 17 menu-launched dialogs in GridLock."""

from __future__ import annotations

import os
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

from e2e.chrome.all_dialogs_prefs_pages_cases import (  # noqa: E402, F401
    AllDialogsPrefsPagesCasesMixin,
)
from e2e.chrome.all_dialogs_helpers import (  # noqa: E402, F401
    _close_dialog_with_button,
    _exercise_dialog_safely,
    _find_calculator_fields,
    _find_x11_window_id,
    _finish_helper,
    _is_showing,
    _live_prereqs,
    _open_dialog_via_menu,
    _read_edit_text,
    _safe_query_text,
    _showing_dialogs,
    _trigger_menu_subprocess,
    collect_dialog_label_texts,
    count_interactive_controls,
    DESTRUCTIVE_BUTTON_WORDS,
    detect_validation_error_text,
    DIALOG_ROLES,
    find_dismiss_button,
    format_dialog_coverage_report,
    INTERACTIVE_ROLES,
    TARGET_DIALOG_MENUS,
    VALIDATION_ERROR_TOKENS,
    verify_setting_cancel_vs_persist,
)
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
from e2e.pyatspi_smoke import (  # noqa: E402
    _safe_children,
    _safe_node_name,
    _safe_node_role,
    resolve_gridlock_bin,
)


_LIVE_READY, _LIVE_SKIP_REASON = _live_prereqs()


@unittest.skipUnless(_LIVE_READY, _LIVE_SKIP_REASON)
class TestGuiAllDialogsLive(
    AllDialogsPrefsPagesCasesMixin, unittest.TestCase
):
    """Live AT-SPI2 audit opening, inspecting, exercising, and closing all 17 menu
    dialogs.
    """

    def test_audit_all_menu_dialogs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gridlock-dialogs-cfg-") as tmp:
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=REPO_ROOT,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                assert session.pid is not None
                coverage_rows: list[dict[str, Any]] = []

                mb = find_first(session.frame, role="menu bar", max_depth=3)
                self.assertIsNotNone(mb)

                for menu_name, item_name in TARGET_DIALOG_MENUS:
                    label = f"{menu_name} -> {item_name}"
                    top_m = find_first(mb, role="menu item", name=menu_name, max_depth=2)
                    act_node = find_first(top_m, role="menu item", name=item_name, max_depth=5) if top_m else None
                    self.assertIsNotNone(act_node, f"Menu action '{label}' not found in menu bar")

                    # Hidden dev-only actions (e.g. Tools -> UI Control
                    # Showcase with setVisible(false))
                    # expose an empty AT-SPI2 state set and cannot be triggered
                    # via QMenu.
                    if not get_state_names(act_node):
                        coverage_rows.append(
                            {
                                "dialog_name": label,
                                "opened": "HIDDEN",
                                "controls": 0,
                                "closed": "N/A",
                            }
                        )
                        continue

                    before_count = len(_showing_dialogs(session.app, session.frame))
                    helper = _trigger_menu_subprocess(session.pid, menu_name, item_name)
                    target_node: Any = None
                    is_dock_panel = False
                    is_embedded_view = False

                    try:
                        def _detect_opened() -> Any:
                            nonlocal is_dock_panel, is_embedded_view
                            showing = _showing_dialogs(session.app, session.frame)
                            if len(showing) > before_count:
                                return showing[-1]
                            if item_name == "Execution Control Center...":
                                ecc = find_first(
                                    session.frame,
                                    role="panel",
                                    name="Execution Control Center",
                                    max_depth=4,
                                )
                                if ecc is not None and _is_showing(ecc):
                                    is_dock_panel = True
                                    return ecc
                            if item_name == "Compare Ranks in Memory...":
                                rd = find_first(
                                    session.frame, role="check box", name="RANK DIFF", max_depth=9
                                )
                                if rd is not None and _is_showing(rd):
                                    root = getattr(rd, "parent", None)
                                    while root is not None and find_first(
                                        root, role="button", name="Diff Ranks", max_depth=4
                                    ) is None:
                                        root = getattr(root, "parent", None)
                                    if root is not None:
                                        is_embedded_view = True
                                        return root
                            return None

                        target_node = wait_for(
                            _detect_opened,
                            timeout=6.0,
                            interval=0.1,
                            description=f"dialog/panel for '{label}'",
                        )

                        counts = count_interactive_controls(target_node)
                        self.assertGreater(
                            counts["total"],
                            0,
                            f"Expected interactive controls in '{label}'",
                        )

                        _exercise_dialog_safely(target_node, item_name)

                        if is_embedded_view:
                            hex_chk = find_first(target_node, role="check box", name="HEX DUMP", max_depth=5)
                            if hex_chk is not None and is_enabled(hex_chk):
                                invoke_action(hex_chk, "Press")
                            closed_ok = True
                        else:
                            dismiss_btn = find_dismiss_button(target_node)
                            self.assertIsNotNone(
                                dismiss_btn,
                                f"No safe dismiss button (Cancel/Close/OK) found in '{label}'",
                            )
                            invoke_action(dismiss_btn)

                            if is_dock_panel:
                                wait_for(
                                    lambda n=target_node: not _is_showing(n),
                                    timeout=4.0,
                                    interval=0.1,
                                    description=f"dock panel '{label}' closed",
                                )
                            else:
                                wait_for(
                                    lambda: len(_showing_dialogs(session.app, session.frame)) <= before_count,
                                    timeout=4.0,
                                    interval=0.1,
                                    description=f"dialog '{label}' closed",
                                )
                            closed_ok = True

                        coverage_rows.append(
                            {
                                "dialog_name": label,
                                "opened": True,
                                "controls": counts["total"],
                                "closed": closed_ok,
                            }
                        )
                    finally:
                        _finish_helper(helper)
                        time.sleep(0.1)

                # Main GridLock frame must remain responsive after auditing all
                # 17 dialogs
                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

                report = format_dialog_coverage_report(coverage_rows)
                print(f"\n{report}\n", flush=True)
                self.assertEqual(len(coverage_rows), len(TARGET_DIALOG_MENUS))

    def test_02_preferences_cancel_rollback_and_ok_restart_persistence(self) -> None:
        """Verify Preferences Cancel rolls back edits while OK persists across
        full app restart.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-prefs-persist-") as tmp:
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            initial_state: bool
            after_cancel_state: bool
            expected_changed: bool

            # Phase 1: Toggle Reduced Motion -> Cancel -> verify rolled back ->
            # Toggle -> OK
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=REPO_ROOT,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                before = len(_showing_dialogs(session.app, session.frame))
                dlg, helper = _open_dialog_via_menu(session, "Edit", "Preferences...")
                try:
                    rm_chk = wait_for(
                        lambda: find_first(dlg, role="check box", name_regex=r"Reduce motion", max_depth=8),
                        timeout=4.0,
                        interval=0.1,
                        description="Reduce motion checkbox in Preferences",
                    )
                    initial_state = is_checked(rm_chk)
                    expected_changed = not initial_state
                    invoke_action(rm_chk, "Press")
                    wait_for(
                        lambda: is_checked(rm_chk) == expected_changed,
                        timeout=3.0,
                        interval=0.05,
                        description="Reduce motion toggled before Cancel",
                    )
                    _close_dialog_with_button(session, dlg, "Cancel", before)
                finally:
                    _finish_helper(helper)
                    time.sleep(0.15)

                # Reopen Preferences and verify Cancel rolled back the staged
                # edit
                dlg2, helper2 = _open_dialog_via_menu(session, "Edit", "Preferences...")
                try:
                    rm_chk2 = wait_for(
                        lambda: find_first(dlg2, role="check box", name_regex=r"Reduce motion", max_depth=8),
                        timeout=4.0,
                        interval=0.1,
                        description="Reduce motion checkbox after Cancel",
                    )
                    after_cancel_state = is_checked(rm_chk2)
                    self.assertEqual(
                        after_cancel_state,
                        initial_state,
                        "Preferences Cancel did not roll back Reduce motion checkbox",
                    )

                    # Now toggle and click OK to persist across restart
                    invoke_action(rm_chk2, "Press")
                    wait_for(
                        lambda: is_checked(rm_chk2) == expected_changed,
                        timeout=3.0,
                        interval=0.05,
                        description="Reduce motion toggled before OK",
                    )
                    _close_dialog_with_button(session, dlg2, "OK", before)
                finally:
                    _finish_helper(helper2)
                    time.sleep(0.2)

            # Confirm config.toml reflects the saved setting on disk
            cfg_toml = cfg_dir / "config.toml"
            self.assertTrue(cfg_toml.is_file(), f"Expected config.toml written in {cfg_dir}")
            cfg_text = cfg_toml.read_text(encoding="utf-8")
            expected_toml_val = "true" if expected_changed else "false"
            self.assertIn(
                f"reduced_motion = {expected_toml_val}",
                cfg_text,
                f"Expected reduced_motion = {expected_toml_val} persisted in config.toml",
            )

            # Phase 2: Full app restart against same --config-dir; reopen
            # Preferences and verify persisted
            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=REPO_ROOT,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as restarted:
                before = len(_showing_dialogs(restarted.app, restarted.frame))
                dlg3, helper3 = _open_dialog_via_menu(restarted, "Edit", "Preferences...")
                try:
                    rm_chk3 = wait_for(
                        lambda: find_first(dlg3, role="check box", name_regex=r"Reduce motion", max_depth=8),
                        timeout=4.0,
                        interval=0.1,
                        description="Reduce motion checkbox after restart",
                    )
                    after_restart_state = is_checked(rm_chk3)
                    _close_dialog_with_button(restarted, dlg3, "Cancel", before)
                finally:
                    _finish_helper(helper3)

            ok, reason = verify_setting_cancel_vs_persist(
                initial=initial_state,
                after_cancel=after_cancel_state,
                expected_changed=expected_changed,
                after_restart=after_restart_state,
            )
            self.assertTrue(ok, reason)

    def test_03_invalid_input_validation_in_numeric_and_path_dialogs(self) -> None:
        """Verify numeric and path/endpoint dialogs surface real validation errors
        on invalid input.
        """
        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        with tempfile.TemporaryDirectory(prefix="gridlock-dialogs-val-") as tmp:
            cfg_dir = Path(tmp) / "cfg"
            cfg_dir.mkdir(parents=True, exist_ok=True)

            with GridLockSession(
                gridlock_bin=gridlock_bin,
                workspace=REPO_ROOT,
                extra_args=["--config-dir", str(cfg_dir)],
                timeout=15.0,
                artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
            ) as session:
                # 1. Numeric validation in Programmer's Calculator (invalid HEX
                # input + recovery)
                before = len(_showing_dialogs(session.app, session.frame))
                calc_dlg, calc_helper = _open_dialog_via_menu(session, "Tools", "Programmer's Calculator...")
                try:
                    calc_fields = _find_calculator_fields(calc_dlg)
                    self.assertIn(
                        "hex",
                        calc_fields,
                        f"Expected HEX base input in Programmer's Calculator (got {sorted(calc_fields.keys())})",
                    )
                    self.assertIn("dec", calc_fields, "Expected DEC base input in Programmer's Calculator")
                    set_text(calc_fields["hex"], "ZZZZ_NOT_HEX")
                    calc_err = wait_for(
                        lambda: detect_validation_error_text(collect_dialog_label_texts(calc_dlg)),
                        timeout=4.0,
                        interval=0.1,
                        description="invalid HEX validation label in Programmer's Calculator",
                    )
                    self.assertIn("invalid", calc_err.lower())
                    # Recover with valid HEX input (0x2A == 42)
                    set_text(calc_fields["hex"], "2A")
                    wait_for(
                        lambda: _read_edit_text(calc_fields["dec"]).strip() == "42",
                        timeout=4.0,
                        interval=0.1,
                        description="DEC synchronized to 42 after valid HEX '2A'",
                    )
                    dismiss = find_dismiss_button(calc_dlg)
                    self.assertIsNotNone(dismiss)
                    assert dismiss is not None
                    invoke_action(dismiss, "Press")
                    wait_for(
                        lambda: len(_showing_dialogs(session.app, session.frame)) <= before,
                        timeout=4.0,
                        interval=0.1,
                        description="Programmer's Calculator closed",
                    )
                finally:
                    _finish_helper(calc_helper)
                    time.sleep(0.1)

                # 2. Remote endpoint / path-style validation in Attach to
                # Process -> Remote Target
                before = len(_showing_dialogs(session.app, session.frame))
                attach_dlg, attach_helper = _open_dialog_via_menu(session, "Debug", "Attach to Process...")
                try:
                    remote_tab = wait_for(
                        lambda: find_first(attach_dlg, role="page tab", name_regex=r"Remote", max_depth=8),
                        timeout=4.0,
                        interval=0.1,
                        description="Remote Target tab in Attach to Process",
                    )
                    invoke_action(remote_tab, "Press")
                    time.sleep(0.2)
                    remote_edits = [
                        e
                        for e in find_all(attach_dlg, role="text", max_depth=8)
                        if is_enabled(e) and _is_showing(e)
                    ]
                    self.assertGreater(len(remote_edits), 0, "Expected endpoint input on Remote Target tab")
                    set_text(remote_edits[0], "not_a_valid_host_or_port")
                    remote_err = wait_for(
                        lambda: detect_validation_error_text(collect_dialog_label_texts(attach_dlg)),
                        timeout=4.0,
                        interval=0.1,
                        description="invalid endpoint validation label in Attach to Process",
                    )
                    self.assertIn("invalid", remote_err.lower())
                    connect_btn = find_first(
                        attach_dlg, role="button", name_regex=r"Connect Remote", max_depth=8
                    )
                    if connect_btn is not None:
                        self.assertFalse(
                            is_enabled(connect_btn),
                            "Connect Remote Target button must be disabled for invalid endpoint",
                        )
                    _close_dialog_with_button(session, attach_dlg, "Cancel", before)
                finally:
                    _finish_helper(attach_helper)
                    time.sleep(0.1)

                # 3. Path validation in File -> New Project...
                # (nonexistent/empty location)
                mb = find_first(session.frame, role="menu bar", max_depth=3)
                file_menu = find_first(mb, role="menu item", name="File", max_depth=2)
                new_proj_item = find_first(file_menu, role="menu item", name="New Project...", max_depth=5)
                if new_proj_item is not None and get_state_names(new_proj_item):
                    before = len(_showing_dialogs(session.app, session.frame))
                    wiz_dlg, wiz_helper = _open_dialog_via_menu(session, "File", "New Project...")
                    try:
                        wiz_edits = [
                            e
                            for e in find_all(wiz_dlg, role="text", max_depth=8)
                            if is_enabled(e) and _is_showing(e)
                        ]
                        if len(wiz_edits) >= 3:
                            # Clear project name and set an unwritable/invalid
                            # workspace directory
                            set_text(wiz_edits[0], "")
                            set_text(wiz_edits[2], "/proc/nonexistent_gridlock_dir_999/sub")
                            wiz_err = wait_for(
                                lambda: detect_validation_error_text(collect_dialog_label_texts(wiz_dlg))
                                or (
                                    "disabled_create"
                                    if (
                                        (
                                            create_b := (
                                                find_first(wiz_dlg, role="button", name="Create Project", max_depth=8)
                                                or find_first(wiz_dlg, role="button", name="OK", max_depth=8)
                                            )
                                        )
                                        is not None
                                        and not is_enabled(create_b)
                                    )
                                    else None
                                ),
                                timeout=4.0,
                                interval=0.1,
                                description="New Project path/name validation error or disabled Create Project",
                            )
                            self.assertTrue(bool(wiz_err))
                        _close_dialog_with_button(session, wiz_dlg, "Cancel", before)
                    finally:
                        _finish_helper(wiz_helper)

                tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                self.assertIsNotNone(tb)
                self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))

    def test_04_dialogs_opened_via_shortcuts_and_context_menu(self) -> None:
        """Verify dialogs open via keyboard shortcuts (Ctrl+,, Ctrl+Alt+C) and
        Breakpoints context menu.
        """
        if not shutil.which("xdotool"):
            self.skipTest("xdotool not installed; required for shortcut and context-menu input")

        import pyatspi  # type: ignore[import-not-found]

        gridlock_bin = resolve_gridlock_bin(os.environ.get("GRIDLOCK_BIN"), workspace_root=REPO_ROOT)
        assert gridlock_bin is not None

        prev_qpa = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        try:
            with tempfile.TemporaryDirectory(prefix="gridlock-dialogs-sc-") as tmp:
                cfg_dir = Path(tmp) / "cfg"
                cfg_dir.mkdir(parents=True, exist_ok=True)

                with GridLockSession(
                    gridlock_bin=gridlock_bin,
                    workspace=REPO_ROOT,
                    extra_args=["--config-dir", str(cfg_dir)],
                    timeout=15.0,
                    artifacts_dir=REPO_ROOT / "qa_results" / "artifacts",
                ) as session:
                    assert session.pid is not None
                    wid = _find_x11_window_id(session.pid, timeout=6.0)
                    self.assertIsNotNone(wid, f"No visible X11 window found for PID {session.pid}")
                    assert wid is not None

                    def _activate_main() -> None:
                        subprocess.run(
                            ["xdotool", "windowactivate", "--sync", wid],
                            capture_output=True,
                            timeout=4.0,
                            shell=False,
                            check=False,
                        )
                        time.sleep(0.15)

                    # 1. Open Preferences via Ctrl+, keyboard shortcut
                    _activate_main()
                    before = len(_showing_dialogs(session.app, session.frame))
                    subprocess.run(
                        ["xdotool", "key", "--window", wid, "ctrl+comma"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    pref_dlg = wait_for(
                        lambda: (
                            _showing_dialogs(session.app, session.frame)[-1]
                            if len(_showing_dialogs(session.app, session.frame)) > before
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Preferences dialog via Ctrl+, shortcut",
                    )
                    self.assertIn("preference", _safe_node_name(pref_dlg).lower())
                    self.assertGreater(count_interactive_controls(pref_dlg)["total"], 0)
                    _close_dialog_with_button(session, pref_dlg, "Cancel", before)
                    time.sleep(0.15)

                    # 2. Open Programmer's Calculator via Ctrl+Alt+C keyboard
                    # shortcut
                    _activate_main()
                    before = len(_showing_dialogs(session.app, session.frame))
                    subprocess.run(
                        ["xdotool", "key", "--window", wid, "ctrl+alt+c"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    calc_dlg = wait_for(
                        lambda: (
                            _showing_dialogs(session.app, session.frame)[-1]
                            if len(_showing_dialogs(session.app, session.frame)) > before
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Programmer's Calculator dialog via Ctrl+Alt+C shortcut",
                    )
                    self.assertIn("calculator", _safe_node_name(calc_dlg).lower())
                    self.assertGreater(count_interactive_controls(calc_dlg)["total"], 0)
                    dismiss = find_dismiss_button(calc_dlg)
                    self.assertIsNotNone(dismiss)
                    assert dismiss is not None
                    invoke_action(dismiss, "Press")
                    wait_for(
                        lambda: len(_showing_dialogs(session.app, session.frame)) <= before,
                        timeout=4.0,
                        interval=0.1,
                        description="Calculator closed after shortcut launch",
                    )
                    time.sleep(0.15)

                    # 3. Open Add Function Breakpoint dialog via Breakpoints
                    # dock right-click context menu
                    _activate_main()
                    tb_sc = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb_sc, "Main Toolbar not found")
                    dbg_toggle = find_first(tb_sc, role="check box", name="DEBUG", max_depth=3)
                    if dbg_toggle is not None and is_enabled(dbg_toggle) and not is_checked(dbg_toggle):
                        invoke_action(dbg_toggle, "Press")
                        time.sleep(0.25)
                    bp_tab = find_first(session.frame, role="page tab", name="Breakpoints", max_depth=5)
                    if bp_tab is not None and is_enabled(bp_tab):
                        invoke_action(bp_tab, "Press")
                        time.sleep(0.2)
                    bp_panel = find_first(session.frame, role="panel", name="Breakpoints", max_depth=3)
                    self.assertIsNotNone(bp_panel, "Breakpoints dock panel not found")
                    bp_tree = find_first(bp_panel, role="tree", name="Breakpoints list", max_depth=6)
                    self.assertIsNotNone(bp_tree, "Breakpoints list tree not found")
                    ext = wait_for(
                        lambda: (
                            e
                            if (
                                (e := bp_tree.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)).width > 10
                                and e.height > 10
                            )
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="visible Breakpoints list tree extents",
                    )
                    frame_ext = session.frame.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                    rel_x = int((ext.x - frame_ext.x) + min(max(24, ext.width // 2), ext.width - 8))
                    rel_y = int((ext.y - frame_ext.y) + min(max(36, ext.height // 2), ext.height - 8))

                    before = len(_showing_dialogs(session.app, session.frame))
                    _activate_main()
                    subprocess.run(
                        ["xdotool", "mousemove", "--window", wid, str(max(8, rel_x)), str(max(8, rel_y))],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.08)
                    subprocess.run(
                        ["xdotool", "click", "3"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.25)
                    # Trigger first context menu item ("Add Function
                    # Breakpoint...") via keyboard
                    # so modal QInputDialog::getText opens cleanly without
                    # blocking AT-SPI2.
                    subprocess.run(
                        ["xdotool", "key", "Down"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )
                    time.sleep(0.05)
                    subprocess.run(
                        ["xdotool", "key", "Return"],
                        capture_output=True,
                        timeout=4.0,
                        shell=False,
                        check=False,
                    )

                    ctx_dlg = wait_for(
                        lambda: (
                            _showing_dialogs(session.app, session.frame)[-1]
                            if len(_showing_dialogs(session.app, session.frame)) > before
                            else None
                        ),
                        timeout=5.0,
                        interval=0.1,
                        description="Add Function Breakpoint dialog opened via Breakpoints context menu",
                    )
                    self.assertIn("breakpoint", _safe_node_name(ctx_dlg).lower())
                    self.assertGreater(len(find_all(ctx_dlg, role="text", max_depth=6)), 0)
                    _close_dialog_with_button(session, ctx_dlg, "Cancel", before)

                    # Main frame remains responsive with zero leftover dialogs
                    self.assertEqual(len(_showing_dialogs(session.app, session.frame)), 0)
                    tb = find_first(session.frame, role="tool bar", name="Main Toolbar", max_depth=3)
                    self.assertIsNotNone(tb)
                    self.assertTrue(is_enabled(find_first(tb, role="check box", name="SOURCE", max_depth=2)))
        finally:
            if prev_qpa is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = prev_qpa


if __name__ == "__main__":
    unittest.main()
